#include <arpa/inet.h>
#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>

#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstring>
#include <iostream>
#include <optional>
#include <sstream>

#include "engine.hpp"
namespace rc {
namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;
constexpr size_t max_upload = 64 * 1024 * 1024, max_pcm = 120 * 1024 * 1024,
                 max_response = 16 * 1024 * 1024;
// Separate opt-in qualification protocol. Legacy RCASR001 limits stay intact.
// The decoder's existing hard bounds are retained, not silently relaxed.
constexpr uint64_t long_upload = 500ULL * 1024 * 1024,
                   long_pcm = 1024ULL * 1024 * 1024, long_seconds = 7200;
constexpr uint64_t full_pcm = 2ULL * 1024 * 1024 * 1024, full_seconds = 8 * 3600;
constexpr uint64_t spool_reserve = 128ULL * 1024 * 1024;
constexpr int block_seconds = 240, block_context = 8;
struct Limits {
  uint64_t upload = max_upload, pcm = max_pcm, seconds = 600;
  std::string scratch = "/tmp";
  bool extended = false;
  bool normalized = false;
  bool diarization = false;
};
Limits extended_limits(const std::string& scratch, bool full = false) {
  struct stat st{};
  require(!scratch.empty() && scratch.front() == '/' && scratch != "/tmp" &&
              !lstat(scratch.c_str(), &st) && S_ISDIR(st.st_mode) &&
              st.st_uid == geteuid() && !(st.st_mode & 0077) && fs::is_empty(scratch),
          "extended ASR requires a dedicated private disk spool");
  return {long_upload, full ? full_pcm : long_pcm, full ? full_seconds : long_seconds, scratch, true, full};
}
struct Fd {
  int fd = -1;
  explicit Fd(int f = -1) : fd(f) {}
  ~Fd() {
    if (fd >= 0) close(fd);
  }
  Fd(const Fd&) = delete;
  Fd& operator=(const Fd&) = delete;
};
// V3 exclusively owns the two dedicated private mount directories. A
// restart may reclaim only the exact known temporary files of an abandoned
// native process, never arbitrary volume contents or external paths.
int lock_directory(const fs::path& path, mode_t forbidden) {
  Fd fd(open(path.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
  struct stat st{};
  require(fd.fd >= 0 && !fstat(fd.fd, &st) && S_ISDIR(st.st_mode) &&
              st.st_uid == geteuid() && !(st.st_mode & forbidden),
          "unsafe recovery directory");
  require(flock(fd.fd, LOCK_EX | LOCK_NB) == 0, "native directory is in use");
  int out = fd.fd; fd.fd = -1;
  return out;
}
struct StaleDirectory {
  std::string name;
  dev_t device;
  ino_t inode;
  std::vector<std::string> files;
};
bool temporary_name(const std::string& name) {
  if (name.size() != 16 || name.compare(0, 10, "rc-native-") != 0) return false;
  return std::all_of(name.begin()+10, name.end(), [](char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9');
  });
}
bool temporary_file(const std::string& name) {
  static const std::array<std::string, 9> allowed{
      "recording.wav", "recording.mp3", "recording.m4a", "recording.ogg",
      "recording.flac", "recording.webm", "recording.mp4", "channel-1.wav", "channel-2.wav"};
  return std::find(allowed.begin(), allowed.end(), name) != allowed.end();
}
void reclaim_spool(const fs::path& root, int rootfd) {
  std::vector<StaleDirectory> abandoned;
  // Validate the complete inventory BEFORE deleting anything. Unknown files,
  // symlinks, hard links, other owners or nested directories require review.
  for (auto& entry : fs::directory_iterator(root)) {
    require(abandoned.size() < 8, "too many abandoned spool directories");
    auto name = entry.path().filename().string();
    require(temporary_name(name), "unknown private spool entry");
    Fd dir(openat(rootfd, name.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    struct stat st{};
    require(dir.fd >= 0 && !fstat(dir.fd, &st) && st.st_uid == geteuid() && !(st.st_mode & 0077),
            "unsafe abandoned spool directory");
    StaleDirectory item{name, st.st_dev, st.st_ino, {}};
    for (auto& f : fs::directory_iterator(entry.path())) {
      require(item.files.size() < 4, "too many abandoned spool files");
      auto file = f.path().filename().string();
      struct stat info{};
      require(temporary_file(file) && !fstatat(dir.fd, file.c_str(), &info, AT_SYMLINK_NOFOLLOW) &&
                  S_ISREG(info.st_mode) && info.st_uid == geteuid() && info.st_nlink == 1 &&
                  !(info.st_mode & 0077),
              "unknown or unsafe abandoned spool file");
      item.files.push_back(file);
    }
    abandoned.push_back(std::move(item));
  }
  // Non-recursive unlinkat calls cannot traverse a symlink or a nested path.
  for (auto& item : abandoned) {
    Fd dir(openat(rootfd, item.name.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    struct stat st{};
    require(dir.fd >= 0 && !fstat(dir.fd, &st) && st.st_dev == item.device && st.st_ino == item.inode,
            "abandoned spool directory changed");
    for (auto& file : item.files)
      require(unlinkat(dir.fd, file.c_str(), 0) == 0, "abandoned spool cleanup failed");
    struct stat current{};
    require(!fstatat(rootfd, item.name.c_str(), &current, AT_SYMLINK_NOFOLLOW) &&
                current.st_dev == item.device && current.st_ino == item.inode &&
                unlinkat(rootfd, item.name.c_str(), AT_REMOVEDIR) == 0,
            "abandoned spool directory cleanup failed");
  }
  if (!abandoned.empty()) std::cerr << "Reclaimed abandoned private native spool directories: " << abandoned.size() << "\n";
}

void reclaim_socket(const std::string& path, int parentfd) {
  require(!path.empty() && path.size() <= 100 && path[0] == '/', "invalid socket path");
  auto name = fs::path(path).filename().string();
  require(name == "asr.sock", "V3 recovery requires the dedicated asr.sock endpoint");
  struct stat st{};
  if (fstatat(parentfd, name.c_str(), &st, AT_SYMLINK_NOFOLLOW) < 0) {
    require(errno == ENOENT, "cannot inspect previous socket");
    return;
  }
  require(S_ISSOCK(st.st_mode) && st.st_uid == geteuid(), "unsafe stale socket entry");
  Fd probe(socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0));
  require(probe.fd >= 0, "socket recovery probe");
  sockaddr_un addr{}; addr.sun_family = AF_UNIX;
  memcpy(addr.sun_path, path.c_str(), path.size()+1);
  int connected = connect(probe.fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr));
  require(connected < 0 && errno == ECONNREFUSED, "previous socket may still be live");
  struct stat current{};
  require(!fstatat(parentfd, name.c_str(), &current, AT_SYMLINK_NOFOLLOW) &&
              current.st_dev == st.st_dev && current.st_ino == st.st_ino &&
              unlinkat(parentfd, name.c_str(), 0) == 0, "previous socket changed");
  std::cerr << "Reclaimed abandoned native socket\n";
}

struct Temp {
  fs::path path;
  explicit Temp(const std::string& root = "/tmp") {
    std::string pattern = root + "/rc-native-XXXXXX";
    std::vector<char> dir(pattern.begin(), pattern.end());
    dir.push_back(0);
    auto p = mkdtemp(dir.data());
    if (!p) throw std::runtime_error("temporary directory");
    path = p;
  }
  ~Temp() {
    std::error_code e;
    fs::remove_all(path, e);
  }
};
inline void wait_io(int fd, short event, Clock::time_point deadline) {
  while (true) {
    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                  deadline - Clock::now())
                  .count();
    require(ms > 0, "deadline exceeded");
    pollfd p{fd, event, 0};
    int n = poll(&p, 1, int(std::min<int64_t>(ms, 2147483647)));
    if (n < 0 && errno == EINTR) continue;
    require(n > 0 && !(p.revents & (POLLERR | POLLNVAL)), "I/O deadline");
    return;
  }
}
std::string child(const std::vector<std::string>& argv, int seconds,
                  size_t cap = 512) {
  int p[2];
  if (pipe2(p, O_CLOEXEC | O_NONBLOCK) < 0) throw std::runtime_error("pipe");
  Fd reader(p[0]), writer(p[1]);
  std::vector<char*> args;
  for (auto& a : argv) args.push_back(const_cast<char*>(a.c_str()));
  args.push_back(nullptr);
  pid_t pid = fork();
  if (pid < 0) throw std::runtime_error("fork");
  if (pid == 0) {
    dup2(writer.fd, STDOUT_FILENO);
    int err = open("/dev/null", O_WRONLY);
    if (err >= 0) dup2(err, STDERR_FILENO);
    close(reader.fd);
    close(writer.fd);
    if (err >= 0) close(err);
    fcntl(STDOUT_FILENO, F_SETFL, 0);
    execv(args[0], args.data());
    _exit(127);
  }
  close(writer.fd);
  writer.fd = -1;
  std::string out;
  int status = 0;
  auto deadline = Clock::now() + std::chrono::seconds(seconds);
  try {
    while (true) {
      wait_io(reader.fd, POLLIN, deadline);
      char buf[512];
      ssize_t n = read(reader.fd, buf, sizeof(buf));
      if (n < 0 && (errno == EAGAIN || errno == EINTR)) continue;
      require(n >= 0, "child output");
      if (!n) break;
      require(out.size() + n <= cap, "child output exceeded limit");
      out.append(buf, n);
    }
    while (true) {
      auto r = waitpid(pid, &status, WNOHANG);
      if (r == pid) {
        pid = -1;
        break;
      }
      if (r < 0 && errno == EINTR) continue;
      require(r >= 0 && Clock::now() < deadline, "child deadline");
      usleep(10000);
    }
    require(WIFEXITED(status) && WEXITSTATUS(status) == 0,
            "child rejected input");
    return out;
  } catch (...) {
    if (pid > 0) {
      kill(pid, SIGKILL);
      while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {
      }
    }
    throw;
  }
}
void verify(const fs::path& file, const std::string& expected, size_t maximum) {
  require(!fs::is_symlink(file) && fs::is_regular_file(file) &&
              fs::file_size(file) > 0 && fs::file_size(file) <= maximum,
          "invalid model file");
  auto result = child({"/bin/busybox", "sha256sum", file.string()}, 60, 4096);
  require(result.size() >= 65 && result.substr(0, 64) == expected &&
              result[64] == ' ',
          "model hash mismatch");
}
void verify_models(const fs::path& model, const fs::path& vad,
                   const std::string& kind) {
  require(!fs::is_symlink(model) && fs::is_directory(model),
          "invalid model directory");
  std::map<std::string, std::string> hashes{
      {"config.json",
       "14b1b421a90349bc551b881461426b561a874049cb9e4c4864f2ca384f6a7cc5"},
      {"model.bin",
       "1a5afae06a4db91c975c9a9d78be5cc110ee4ea022ad57d55492e4550e936b2a"},
      {"tokenizer.json",
       "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df"},
      {"vocabulary.txt",
       "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf"}};
  if (kind == "hindi-small") {
    hashes={
      {"config.json","a009751ea519c21514a766f08b33784c0ce0aef4f3fafdc3687f56e33ef35b1a"},
      {"model.bin","0ad00358a5dd71fc8e094a768caa1f67dad9dbb107641cc6323502a0bf7c2ef7"},
      {"tokenizer.json","27fc476bfe7f17299480be2273fc0608e4d5a99aba2ab5dec5374b4482d1a566"},
      {"vocabulary.json","5ad28279db5e546349708b9a74736e2c018737ac5a600f1048f1f26c99b85b47"},
      {"preprocessor_config.json","a6a76d28c93edb273669eb9e0b0636a2bddbb1272c3261e47b7ca6dfdbac1b8d"}
    };
  } else if (kind != "english") {
    require(kind == "multilingual-tiny" || kind == "multilingual-small",
            "unsupported model");
    hashes = {
      {"config.json", "a73a28cdfe1c43ccc7202fa333d1f89c202477271407ae9a7f19afa52039cac8"},
      {"model.bin", "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1"},
      {"tokenizer.json", "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"},
      {"vocabulary.txt", "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"}
    };
    if (kind == "multilingual-small") {
      hashes["config.json"] = "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828";
      hashes["model.bin"] = "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671";
    }
  }
  size_t count = 0;
  for (auto& e : fs::directory_iterator(model)) {
    require(hashes.count(e.path().filename().string()),
            "unexpected model path");
    count++;
  }
  require(count == hashes.size(), "missing model files");
  for (auto& [name, hash] : hashes)
    verify(model / name, hash, ((kind == "multilingual-small" || kind == "hindi-small") && name == "model.bin" ? 500UL : 100UL) * 1024 * 1024);
  verify(vad,
         "59892301a48e373121ff29ef512598b4e5ff7ebba1a461e05d490fb3c21b354b",
         5 * 1024 * 1024);
}
uint32_t u32(const unsigned char* p) {
  return uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) |
         (uint32_t(p[3]) << 24);
}
uint16_t u16(const unsigned char* p) {
  return uint16_t(p[0]) | (uint16_t(p[1]) << 8);
}
Samples read_pcm_range(const fs::path& path, int hz, size_t frames,
                       size_t first, size_t count) {
  require(first <= frames && count > 0 && count <= frames - first,
          "invalid PCM range");
  require(!fs::is_symlink(path) && fs::is_regular_file(path) &&
              fs::file_size(path) == 44 + frames * 2,
          "unexpected PCM file size");
  std::ifstream f(path, std::ios::binary);
  unsigned char h[44];
  require(bool(f.read(reinterpret_cast<char*>(h), 44)), "PCM header");
  require(memcmp(h, "RIFF", 4) == 0 && u32(h + 4) == 36 + frames * 2 &&
              memcmp(h + 8, "WAVEfmt ", 8) == 0 && u32(h + 16) == 16 &&
              u16(h + 20) == 1 && u16(h + 22) == 1 &&
              u32(h + 24) == unsigned(hz) && u32(h + 28) == unsigned(hz * 2) &&
              u16(h + 32) == 2 && u16(h + 34) == 16 &&
              memcmp(h + 36, "data", 4) == 0 && u32(h + 40) == frames * 2,
          "PCM format mismatch");
  require(bool(f.seekg(44 + static_cast<std::streamoff>(first) * 2)), "PCM seek failed");
  Samples samples(count);
  std::array<unsigned char, 65536> block{};
  size_t pos = 0;
  while (pos < count) {
    size_t n = std::min(count - pos, block.size() / 2);
    require(bool(f.read(reinterpret_cast<char*>(block.data()), n * 2)),
            "truncated PCM");
    for (size_t i = 0; i < n; i++)
      samples[pos + i] = int16_t(u16(block.data() + 2 * i)) / 32768.f;
    pos += n;
  }
  return samples;
}
Samples read_pcm(const fs::path& path, int hz, size_t frames) {
  return read_pcm_range(path, hz, frames, 0, frames);
}

// Polyphase version of the existing 96-tap sinc. Integer phase accounting
// avoids re-evaluating trig for every output sample. Block starts are on whole
// seconds; overlapping context keeps edge padding outside the accepted seam.
Samples resample_extended(const Samples& in, int hz) {
  require(!in.empty() && hz >= 8000 && hz <= 96000, "invalid rate");
  if (hz == rate) return in;
  const auto divisor = std::gcd(hz, rate);
  const auto phase_count = rate / divisor;
  std::vector<std::array<double, 96>> weights(phase_count);
  const double cutoff = std::min(1.0, double(rate) / hz) * .94;
  for (int p = 0; p < phase_count; ++p) {
    double frac = double(p) / phase_count;
    for (int t = -47; t <= 48; ++t) {
      double d = frac - t, x = cutoff * d;
      double sinc = x == 0 ? 1 : std::sin(pi * x) / (pi * x);
      weights[p][t + 47] = std::abs(d) > 48 ? 0 :
          cutoff * sinc * (.5 + .5 * std::cos(pi * d / 48));
    }
  }
  size_t n = std::llround(double(in.size()) * rate / hz);
  require(n > 0 && n <= max_samples, "invalid resampled length");
  Samples out(n);
  for (size_t i = 0; i < n; ++i) {
    uint64_t pos = uint64_t(i) * hz;
    int64_t base = pos / rate;
    auto& w = weights[(pos % rate) / divisor];
    double sum = 0, norm = 0;
    for (int t = -47; t <= 48; ++t) {
      int64_t k = base + t;
      if (k < 0 || k >= int64_t(in.size())) continue;
      sum += in[k] * w[t + 47]; norm += w[t + 47];
    }
    require(std::isfinite(sum) && std::abs(norm) > 1e-12, "invalid resampler");
    out[i] = float(sum / norm);
  }
  return out;
}

enum class StereoRelation { Distinct, Duplicate, Ambiguous };

StereoRelation stereo_relation(const fs::path& a, const fs::path& b, int hz, size_t frames) {
  double aa = 0, bb = 0, dd = 0;
  bool different_window = false;
  // A globally similar recording can still contain a separate quiet speaker.
  // Check every quarter-second, not just the whole-file average. Very low
  // codec noise is tolerated, but an independently active channel is not.
  for (size_t offset = 0; offset < frames;) {
    size_t count = std::min(frames - offset, size_t(hz) / 4);
    auto x = read_pcm_range(a, hz, frames, offset, count);
    auto y = read_pcm_range(b, hz, frames, offset, count);
    double aw = 0, bw = 0, dw = 0;
    for (size_t i = 0; i < count; ++i) {
      double p = x[i], q = y[i];
      aw += p * p; bw += q * q; dw += (p - q) * (p - q);
    }
    aa += aw; bb += bw; dd += dw;
    double level = std::sqrt(std::max(aw, bw) / count);
    if (std::sqrt(dw / count) > std::max(.003, .10 * level))
      different_window = true;
    offset += count;
  }
  double level = std::sqrt(std::max(aa, bb) / frames);
  if (level == 0 || std::sqrt(dd / frames) / level >= .08)
    return StereoRelation::Distinct;
  return different_window ? StereoRelation::Ambiguous : StereoRelation::Duplicate;
}

std::vector<Word> extended_words(const fs::path& path, int hz, size_t frames,
                                 Engine& engine, Clock::time_point deadline,
                                 const std::optional<fs::path>& mix = std::nullopt,
                                 std::vector<UnclearInterval>* unclear = nullptr) {
  std::vector<Word> all;
  int prev_end = 0;
  const uint64_t core_size = uint64_t(hz) * block_seconds;
  const uint64_t context_size = uint64_t(hz) * block_context;
  for (uint64_t core = 0; core < frames; core += core_size) {
    require(Clock::now() < deadline, "extended inference deadline");
    uint64_t start = core > context_size ? core - context_size : 0;
    uint64_t end = std::min<uint64_t>(frames, core + core_size + context_size);
    auto input = read_pcm_range(path, hz, frames, start, end-start);
    if (mix) {
      auto right = read_pcm_range(*mix, hz, frames, start, end-start);
      for (size_t j = 0; j < input.size(); ++j)
        input[j] = (input[j] + right[j]) * .5f;
    }
    auto audio = resample_extended(input, hz);
    Samples().swap(input);
    if (confidence_diagnostics_enabled())
      std::fprintf(stderr,"RC_BLOCK start=%.3f end=%.3f core=%.3f\n",double(start)/hz,double(end)/hz,double(core)/hz);
    std::vector<UnclearInterval> block_unclear;
    auto words = engine.words(audio,unclear ? &block_unclear : nullptr);
    require(Clock::now() < deadline, "extended inference deadline");
    double offset_s = double(start) / hz;
    // Only publish a gap in the uniquely owned non-seam part of a block.
    // Any uncertainty crossing the overlap between windows still fails closed.
    if (unclear) for (auto gap:block_unclear) {
      gap.start+=offset_s; gap.end+=offset_s;
      double owned_start=double(core+(core?context_size:0))/hz;
      double owned_end=double(std::min<uint64_t>(frames,core+core_size) -
                        (core+core_size<frames?context_size:0))/hz;
      require(gap.start>=owned_start && gap.end<=owned_end &&
              unclear->size()<max_unclear_intervals &&
              (unclear->empty() || unclear->back().end<=gap.start), "unclear audio crosses an inference seam");
      unclear->push_back(gap);
    }
    for (auto& w : words) { w.start += offset_s; w.end += offset_s; }
    int start_at = std::llround(double(start) * rate / hz);
    int end_at = std::llround(double(end) * rate / hz);
    int seam = std::llround(double(core) * rate / hz);
    // If an entire context is silent on one side, there are no duplicate words
    // to match. Only append directly across an actual non-overlapping gap.
    if (!all.empty() && !words.empty() &&
        (all.back().end <= double(start_at)/rate ||
         words.front().start >= double(prev_end)/rate ||
         (all.back().end <= double(seam)/rate - .5 &&
          words.front().start >= double(seam)/rate + .5))) {
      require(words.front().start >= all.back().end - .002, "overlapping windows");
      all.insert(all.end(), words.begin(), words.end());
    } else if (!words.empty()) {
      join(all, words, seam, prev_end, start_at);
    } else if (!all.empty()) {
      require(all.back().end <= double(seam)/rate + .5, "unreconciled silent window");
    }
    require(all.size() <= 100000, "word limit");
    prev_end = end_at;
  }
  return all;
}

// A distinct V4 contract is required for anonymous mono speaker labels.
struct SpeakerSpan { double start, end; int label; };
void diarize_words(std::vector<Word>& words, const fs::path& left,
    const std::optional<fs::path>& right, double duration, Clock::time_point deadline) {
  int seconds = std::chrono::duration_cast<std::chrono::seconds>(deadline-Clock::now()).count();
  require(seconds > 0, "diarization deadline");
  std::vector<std::string> args{"/opt/diarization/bin/replaycue-diarize",
      "/fixtures/diarization-segmentation.onnx", "/fixtures/diarization-embedding.onnx",
      left.string(), "120"};
  if(right) args.push_back(right->string());
  std::istringstream input(child(args, seconds, 8*1024*1024));
  std::vector<SpeakerSpan> spans;
  std::string line;
  while(std::getline(input,line)) {
    std::istringstream row(line); double a,b; int label; std::string extra;
    require(bool(row >> a >> b >> label) && !(row >> extra), "invalid diarization row");
    require(std::isfinite(a) && std::isfinite(b) && a >= 0 && a < b && b <= duration+.002 &&
      label >= 0 && label <= 16 && spans.size()<100000, "invalid diarization span");
    spans.push_back({a,std::min(b,duration),label});
  }
  require(input.eof() && !spans.empty(), "diarization output unavailable");
  std::stable_sort(spans.begin(),spans.end(),[](auto a,auto b){return a.start<b.start;});
  size_t next=0,known=0; std::vector<SpeakerSpan> active;
  for(auto& w:words) {
    active.erase(std::remove_if(active.begin(),active.end(),[&](auto s){return s.end<=w.start;}),active.end());
    while(next<spans.size() && spans[next].start<w.end) {
      if(spans[next].end>w.start)active.push_back(spans[next]);
      ++next;
    }
    require(active.size()<=128,"excessive overlapping diarization spans");
    std::array<double,17> overlap{};
    for(auto s:active)overlap[s.label]+=std::max(0.,std::min(w.end,s.end)-std::max(w.start,s.start));
    double length=w.end-w.start;
    int best=1; for(int i=2;i<=16;++i)if(overlap[i]>overlap[best])best=i;
    double other=0;for(int i=0;i<=16;++i)if(i!=best)other+=overlap[i];
    // No nearest-speaker guess: crossed/overlapping or unsupported words are
    // explicitly marked unknown. Never manufacture a second speaker.
    w.speaker = length>0 && overlap[best]>=.65*length && other<=.20*length ? best : 0;
    if(w.speaker)++known;
  }
  require(known>0,"no confidently aligned speaker evidence");
}
json transcribe(const fs::path& src, Engine& engine, const Limits& limits = {}) {
  require(!fs::is_symlink(src) && fs::is_regular_file(src) &&
              fs::file_size(src) > 0 && fs::file_size(src) <= limits.upload,
          "invalid recording");
  auto deadline = Clock::now() + std::chrono::seconds(limits.normalized ? 19800 : (limits.extended ? 5100 : 900));
  uint64_t pcm_limit = limits.pcm;
  if (limits.extended) {
    auto available = fs::space(limits.scratch).available;
    if (limits.normalized) {
      // V3 reserves headroom and caps the normalized decoder output to
      // actual available bytes. Insufficient space is a rejection, never
      // a partial successful transcript.
      require(available > spool_reserve + 1024*1024, "insufficient private spool space");
      pcm_limit = std::min<uint64_t>(limits.pcm, available - spool_reserve);
    } else require(available >= limits.pcm + spool_reserve,
                   "insufficient private spool space");
  }
  Temp out(limits.scratch);
  std::vector<std::string> decoder_args{
      "/usr/local/bin/replaycue-audio-decode", src.string(), out.path.string(),
      "--max-seconds", std::to_string(limits.seconds), "--max-pcm-bytes", std::to_string(pcm_limit)};
  if (limits.normalized) decoder_args.push_back("--resample-16k");
  auto meta = json::parse(child(decoder_args, limits.normalized ? 3600 : (limits.extended ? 600 : 180)));
  require(meta.is_object() && meta.size() == (limits.normalized ? 5 : 3) &&
              meta.at("sample_rate").is_number_unsigned() &&
              meta.at("channels").is_number_unsigned() &&
              meta.at("frames").is_number_unsigned(),
          "invalid decoder metadata");
  auto hz = meta.at("sample_rate").get<uint64_t>(),
       n = meta.at("channels").get<uint64_t>(),
       frames = meta.at("frames").get<uint64_t>();
  require(hz >= 8000 && hz <= 96000 && (n == 1 || n == 2) && frames > 0 &&
              frames <= hz * limits.seconds && frames * n * 2 <= pcm_limit,
          "invalid decoder bounds");
  double duration = double(frames) / hz;
  if (limits.normalized) {
    require(meta.at("source_rate").is_number_unsigned() &&
                meta.at("source_frames").is_number_unsigned() && hz == rate,
            "invalid normalized decoder metadata");
    auto source_rate = meta.at("source_rate").get<uint64_t>();
    auto source_frames = meta.at("source_frames").get<uint64_t>();
    require(source_rate >= 8000 && source_rate <= 96000 && source_frames > 0 &&
                source_frames <= source_rate * limits.seconds &&
                frames == (source_frames * rate + source_rate / 2) / source_rate,
            "normalized frame count mismatch");
    duration = double(source_frames) / source_rate;
  }
  auto channel_path = [&](size_t i) {
    return out.path / ("channel-" + std::to_string(i + 1) + ".wav");
  };
  std::vector<Samples> channels;
  if (!limits.extended) {
    for (size_t i = 0; i < n; i++)
      channels.push_back(read_pcm(channel_path(i), hz, frames));
  }
  bool downmix = false;
  if (n == 2 && limits.extended) {
    auto relation = stereo_relation(channel_path(0), channel_path(1), hz, frames);
    require(relation != StereoRelation::Ambiguous, "ambiguous near-duplicate stereo");
    // Treat two recordings of the same speech as one logical speaker.
    // Average both tracks, never drop one or label them as two speakers.
    downmix = relation == StereoRelation::Duplicate;
  } else if (n == 2) {
    double a = 0, b = 0, d = 0;
    for (size_t i = 0; i < frames; i++) {
      double x = channels[0][i], y = channels[1][i];
      a += x * x;
      b += y * y;
      d += (x - y) * (x - y);
    }
    double lev = std::max(std::sqrt(a / frames), std::sqrt(b / frames));
    require(!(lev > 0 && std::sqrt(d / frames) / lev < .08),
            "near-duplicate stereo");
  }
  // Release the source PCM after each channel; preserve explicit channel
  // identity.
  std::vector<Word> words;
  std::vector<UnclearInterval> unclear;
  // V3 mono transcription only. Legacy V1/V2, true stereo and research V4
  // remain strict; a multi-channel gap requires a distinct future contract.
  const bool partial_allowed=limits.normalized && !limits.diarization && (n==1 || downmix);
  for (size_t i = 0; i < (downmix ? 1 : n); i++) {
    std::vector<Word> w;
    if (limits.extended) {
      w = extended_words(channel_path(i), hz, frames, engine, deadline,
                         downmix ? std::optional<fs::path>(channel_path(1)) : std::nullopt,
                         partial_allowed ? &unclear : nullptr);
    } else {
      auto audio = resample(channels[i], hz);
      Samples().swap(channels[i]);
      w = engine.words(audio);
    }
    for (auto& word : w) {
      require(word.start >= 0 && word.start <= word.end &&
                  word.end <= duration + .002 && word.start <= duration,
              "word outside recording");
      word.end = std::min(word.end, duration);
      word.speaker = i + 1;
      words.push_back(std::move(word));
    }
    require(words.size() <= 100000, "word limit");
  }
  if (words.empty() && !unclear.empty()) throw SpeechUncertain();
  if (words.empty()) throw NoSpeech();
  if(limits.diarization && (n==1 || downmix))
    diarize_words(words,channel_path(0),downmix ? std::optional<fs::path>(channel_path(1)) : std::nullopt,duration,deadline);
  std::stable_sort(
      words.begin(), words.end(), [](const Word& a, const Word& b) {
        if(a.start!=b.start)return a.start<b.start;
        auto label=[](int speaker){return speaker?"Speaker "+std::to_string(speaker):std::string("Unknown speaker");};
        return label(a.speaker)<label(b.speaker);
      });
  json rows = json::array();
  std::map<int, double> last;
  for (auto& w : words) {
    auto cps = codepoints(w.text);
    require(!cps.empty() && cps.size() <= 4096 &&
                std::any_of(cps.begin(), cps.end(),
                            [](auto cp) { return !whitespace(cp); }) &&
                w.start >= last[w.speaker] - .002,
            "invalid word");
    last[w.speaker] = w.end;
    rows.push_back({{"speaker", w.speaker ? "Speaker " + std::to_string(w.speaker) : "Unknown speaker"},
                    {"start", w.start},
                    {"end", w.end},
                    {"word", w.text}});
  }
  json result={{"version",limits.diarization?2:1},{"duration_seconds",duration},
               {"stereo",n==2&&!downmix},{"words",rows}};
  if (!unclear.empty()) {
    json gaps=json::array(); size_t wi=0; double previous_end=0;
    for (auto gap:unclear) {
      // Round the same way as word timestamps; do not hide a collision.
      double a=std::round(gap.start*1000)/1000;
      double b=std::min(duration,std::round(gap.end*1000)/1000);
      require(std::isfinite(a)&&std::isfinite(b)&&a>=previous_end&&a<b&&b<=duration&&b-a<=3.002,
              "invalid unclear-audio interval");
      while (wi<words.size()&&words[wi].end<=a+.002) ++wi;
      require(wi==words.size()||words[wi].start>=b-.002,"unclear audio overlaps trusted words");
      gaps.push_back({{"start",a},{"end",b}}); previous_end=b;
    }
    result["version"]=3;
    result["unclear_audio"]=gaps;
  }
  return result;
}
void read_exact(int fd, void* ptr, size_t len, Clock::time_point deadline) {
  auto p = static_cast<unsigned char*>(ptr);
  while (len) {
    wait_io(fd, POLLIN, deadline);
    ssize_t n = recv(fd, p, len, MSG_DONTWAIT);
    if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue;
    require(n > 0, "truncated upload");
    p += n;
    len -= n;
  }
}
void write_exact(int fd, const void* ptr, size_t len,
                 Clock::time_point deadline) {
  auto p = static_cast<const unsigned char*>(ptr);
  while (len) {
    wait_io(fd, POLLOUT, deadline);
    ssize_t n = send(fd, p, len, MSG_DONTWAIT | MSG_NOSIGNAL);
    if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue;
    require(n > 0, "response disconnected");
    p += n;
    len -= n;
  }
}
void handle(int fd, Engine& engine, const Limits& limits) {
  json result = {{"version", 1}, {"error", "unavailable"}};
  try {
    auto deadline = Clock::now() + std::chrono::seconds(limits.extended ? 180 : 60);
    std::array<unsigned char, 20> h{};
    read_exact(fd, h.data(), h.size(), deadline);
    const char* magic = limits.diarization ? "RCASR004" : (limits.normalized ? "RCASR003" : (limits.extended ? "RCASR002" : "RCASR001"));
    require(memcmp(h.data(), magic, 8) == 0, "invalid header");
    static const std::map<std::string, std::string> formats{
        {"WAV ", ".wav"}, {"MP3 ", ".mp3"},  {"M4A ", ".m4a"},
        {"OGG ", ".ogg"}, {"FLAC", ".flac"}, {"WEBM", ".webm"},
        {"MP4 ", ".mp4"}};
    auto fmt =
        formats.find(std::string(reinterpret_cast<char*>(h.data() + 8), 4));
    require(fmt != formats.end(), "unknown format");
    uint64_t size = 0;
    for (int i = 12; i < 20; i++) size = (size << 8) | h[i];
    require(size > 0 && size <= limits.upload, "upload exceeds limit");
    if (limits.extended)
      require(fs::space(limits.scratch).available >= size + (limits.normalized ? 1024ULL*1024 : limits.pcm) + spool_reserve,
              "insufficient private spool space");
    Temp temp(limits.scratch);
    auto source = temp.path / ("recording" + fmt->second);
    std::ofstream file(source, std::ios::binary);
    require(bool(file), "upload destination");
    std::array<unsigned char, 65536> buf{};
    while (size) {
      size_t n = std::min<uint64_t>(buf.size(), size);
      read_exact(fd, buf.data(), n, deadline);
      file.write(reinterpret_cast<char*>(buf.data()), n);
      require(bool(file), "upload write");
      size -= n;
    }
    file.close();
    require(bool(file), "upload close");
    wait_io(fd, POLLIN, deadline);
    char extra;
    require(recv(fd, &extra, 1, MSG_DONTWAIT) == 0, "trailing upload bytes");
    result = transcribe(source, engine, limits);
  } catch (const NoSpeech&) {
    result = {{"version", 1}, {"error", "no_speech"}};
  } catch (const Invalid&) {
    result = {{"version", 1}, {"error", "invalid_recording"}};
  } catch (...) {
  }
  try {
    auto body = result.dump();
    if (body.empty() || body.size() > max_response)
      body = "{\"version\":1,\"error\":\"unavailable\"}";
    uint32_t n = htonl(body.size());
    auto deadline = Clock::now() + std::chrono::seconds(30);
    write_exact(fd, &n, sizeof(n), deadline);
    write_exact(fd, body.data(), body.size(), deadline);
    shutdown(fd, SHUT_WR);
  } catch (...) {
  }
}
volatile sig_atomic_t stop = 0;
void on_signal(int) { stop = 1; }
void serve(const std::string& path, Engine& engine, const Limits& limits) {
  require(!path.empty() && path.size() <= 100 && path[0] == '/',
          "invalid socket path");
  auto parent = fs::path(path).parent_path();
  struct stat st{};
  require(!lstat(parent.c_str(), &st) && S_ISDIR(st.st_mode) &&
              !(st.st_mode & S_IWOTH),
          "unsafe socket directory");
  require(lstat(path.c_str(), &st) < 0 && errno == ENOENT,
          "socket already exists");
  Fd server(socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0));
  require(server.fd >= 0, "socket");
  sockaddr_un addr{};
  addr.sun_family = AF_UNIX;
  memcpy(addr.sun_path, path.c_str(), path.size() + 1);
  require(
      bind(server.fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) == 0,
      "bind");
  struct stat identity{};
  if (lstat(path.c_str(), &identity) < 0)
    throw std::runtime_error("socket identity");
  struct Cleanup {
    std::string path;
    struct stat id;
    ~Cleanup() {
      struct stat s{};
      if (!lstat(path.c_str(), &s) && S_ISSOCK(s.st_mode) &&
          s.st_dev == id.st_dev && s.st_ino == id.st_ino)
        unlink(path.c_str());
    }
  } cleanup{path, identity};
  require(!chmod(path.c_str(), 0660) && !listen(server.fd, 1),
          "socket permissions/listen");
  signal(SIGTERM, on_signal);
  signal(SIGINT, on_signal);
  while (!stop) {
    pollfd p{server.fd, POLLIN, 0};
    int n = poll(&p, 1, 250);
    if (n < 0 && errno == EINTR) continue;
    require(n >= 0, "socket poll");
    if (n == 0) continue;
    Fd conn(accept4(server.fd, nullptr, nullptr, SOCK_CLOEXEC | SOCK_NONBLOCK));
    if (conn.fd < 0 && (errno == EAGAIN || errno == EINTR)) continue;
    require(conn.fd >= 0, "accept");
    handle(conn.fd, engine, limits);
  }
}
}  // namespace rc
int main(int argc, char** argv) {
  try {
    if (argc != 5 && argc != 7 && argc != 8)
      throw std::runtime_error("native-asr (--source|--socket) PATH MODEL VAD [MODEL_KIND LANGUAGE] or (--source-long|--socket-long|--source-full|--socket-full|--socket-diarized) PATH MODEL VAD MODEL_KIND LANGUAGE PRIVATE_SPOOL");
    umask(0077);
    std::string kind = argc >= 7 ? argv[5] : "english";
    std::string lang = argc >= 7 ? argv[6] : "en";
    rc::require((lang == "auto" || ((lang.size() == 2 || lang.size() == 3) &&
                     std::all_of(lang.begin(), lang.end(), [](char c) { return c >= 'a' && c <= 'z'; }))) &&
                    (kind != "english" || lang == "en") && (kind != "hindi-small" || lang == "hi"),
                "unsupported language");
    rc::verify_models(argv[3], argv[4], kind);
    std::string mode = argv[1];
    const bool diarization = mode == "--socket-diarized";
    const bool full = mode == "--source-full" || mode == "--socket-full" || diarization;
    const bool extended = full || mode == "--source-long" || mode == "--socket-long";
    rc::require(extended == (argc == 8), "extended mode requires explicit dedicated spool");
    rc::Fd socket_guard, spool_guard;
    if (full && (mode == "--socket-full" || diarization)) {
      rc::require(argv[7][0] == '/' && std::string(argv[7]) != "/tmp" &&
                      rc::fs::path(argv[7]) != rc::fs::path(argv[2]).parent_path(),
                  "invalid private spool mount");
      socket_guard.fd = rc::lock_directory(rc::fs::path(argv[2]).parent_path(), 0027);
      spool_guard.fd = rc::lock_directory(argv[7], 0077);
      rc::reclaim_socket(argv[2], socket_guard.fd);
      rc::reclaim_spool(argv[7], spool_guard.fd);
    }
    rc::Limits limits = extended ? rc::extended_limits(argv[7], full) : rc::Limits{};
    if(diarization) {
      rc::verify("/fixtures/diarization-segmentation.onnx","220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079",32*1024*1024);
      rc::verify("/fixtures/diarization-embedding.onnx","6928c40c3b5c695352998c261cb6f2250c4e52a991e324c0f63c2e10fe7c31f8",64*1024*1024);
      rc::require(access("/opt/diarization/bin/replaycue-diarize",X_OK)==0,"diarization helper unavailable");
      limits.diarization=true;
    }
    rc::Engine engine(argv[3], argv[4], kind != "english", lang, kind=="hindi-small");
    if (mode == "--source" || mode == "--source-long" || mode == "--source-full")
      std::cout << rc::transcribe(argv[2], engine, limits).dump() << "\n";
    else if (mode == "--socket" || mode == "--socket-long" || mode == "--socket-full" || diarization)
      rc::serve(argv[2], engine, limits);
    else
      throw std::runtime_error("unknown mode");
    return 0;
  } catch (const std::exception& e) {
    std::cerr << "native ASR failed: " << e.what() << "\n";
    return 1;
  }
}
