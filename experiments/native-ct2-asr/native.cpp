#include <arpa/inet.h>
#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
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

#include "engine.hpp"
namespace rc {
namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;
constexpr size_t max_upload = 64 * 1024 * 1024, max_pcm = 120 * 1024 * 1024,
                 max_response = 16 * 1024 * 1024;
struct Fd {
  int fd = -1;
  explicit Fd(int f = -1) : fd(f) {}
  ~Fd() {
    if (fd >= 0) close(fd);
  }
  Fd(const Fd&) = delete;
  Fd& operator=(const Fd&) = delete;
};
struct Temp {
  fs::path path;
  Temp() {
    char dir[] = "/tmp/rc-native-XXXXXX";
    auto p = mkdtemp(dir);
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
  if (kind != "english") {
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
    verify(model / name, hash, (kind == "multilingual-small" && name == "model.bin" ? 500UL : 100UL) * 1024 * 1024);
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
Samples read_pcm(const fs::path& path, int hz, size_t frames) {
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
  Samples samples(frames);
  std::array<unsigned char, 65536> block{};
  size_t pos = 0;
  while (pos < frames) {
    size_t n = std::min(frames - pos, block.size() / 2);
    require(bool(f.read(reinterpret_cast<char*>(block.data()), n * 2)),
            "truncated PCM");
    for (size_t i = 0; i < n; i++)
      samples[pos + i] = int16_t(u16(block.data() + 2 * i)) / 32768.f;
    pos += n;
  }
  return samples;
}
json transcribe(const fs::path& src, Engine& engine) {
  require(!fs::is_symlink(src) && fs::is_regular_file(src) &&
              fs::file_size(src) > 0 && fs::file_size(src) <= max_upload,
          "invalid recording");
  Temp out;
  auto meta = json::parse(child(
      {"/usr/local/bin/replaycue-audio-decode", src.string(), out.path.string(),
       "--max-seconds", "600", "--max-pcm-bytes", "125829120"},
      180));
  require(meta.is_object() && meta.size() == 3 &&
              meta.at("sample_rate").is_number_unsigned() &&
              meta.at("channels").is_number_unsigned() &&
              meta.at("frames").is_number_unsigned(),
          "invalid decoder metadata");
  auto hz = meta.at("sample_rate").get<uint64_t>(),
       n = meta.at("channels").get<uint64_t>(),
       frames = meta.at("frames").get<uint64_t>();
  require(hz >= 8000 && hz <= 96000 && (n == 1 || n == 2) && frames > 0 &&
              frames <= hz * 600 && frames * n * 2 <= max_pcm,
          "invalid decoder bounds");
  std::vector<Samples> channels;
  for (size_t i = 0; i < n; i++)
    channels.push_back(read_pcm(
        out.path / ("channel-" + std::to_string(i + 1) + ".wav"), hz, frames));
  if (n == 2) {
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
  double duration = double(frames) / hz;
  for (size_t i = 0; i < n; i++) {
    auto audio = resample(channels[i], hz);
    Samples().swap(channels[i]);
    auto w = engine.words(audio);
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
  if (words.empty()) throw NoSpeech();
  std::stable_sort(
      words.begin(), words.end(), [](const Word& a, const Word& b) {
        return std::tie(a.start, a.speaker) < std::tie(b.start, b.speaker);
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
    rows.push_back({{"speaker", "Speaker " + std::to_string(w.speaker)},
                    {"start", w.start},
                    {"end", w.end},
                    {"word", w.text}});
  }
  return {{"version", 1},
          {"duration_seconds", duration},
          {"stereo", n == 2},
          {"words", rows}};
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
void handle(int fd, Engine& engine) {
  json result = {{"version", 1}, {"error", "unavailable"}};
  try {
    auto deadline = Clock::now() + std::chrono::seconds(60);
    std::array<unsigned char, 20> h{};
    read_exact(fd, h.data(), h.size(), deadline);
    require(memcmp(h.data(), "RCASR001", 8) == 0, "invalid header");
    static const std::map<std::string, std::string> formats{
        {"WAV ", ".wav"}, {"MP3 ", ".mp3"},  {"M4A ", ".m4a"},
        {"OGG ", ".ogg"}, {"FLAC", ".flac"}, {"WEBM", ".webm"},
        {"MP4 ", ".mp4"}};
    auto fmt =
        formats.find(std::string(reinterpret_cast<char*>(h.data() + 8), 4));
    require(fmt != formats.end(), "unknown format");
    uint64_t size = 0;
    for (int i = 12; i < 20; i++) size = (size << 8) | h[i];
    require(size > 0 && size <= max_upload, "upload exceeds limit");
    Temp temp;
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
    result = transcribe(source, engine);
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
void serve(const std::string& path, Engine& engine) {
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
    handle(conn.fd, engine);
  }
}
}  // namespace rc
int main(int argc, char** argv) {
  try {
    if (argc != 5 && argc != 7)
      throw std::runtime_error("native-asr (--source|--socket) PATH MODEL VAD [MODEL_KIND LANGUAGE]");
    umask(0077);
    std::string kind = argc == 7 ? argv[5] : "english";
    std::string lang = argc == 7 ? argv[6] : "en";
    rc::require((lang == "hi" || lang == "en" || lang == "auto") &&
                    (kind != "english" || lang == "en"),
                "unsupported language");
    rc::verify_models(argv[3], argv[4], kind);
    rc::Engine engine(argv[3], argv[4], kind != "english", lang);
    std::string mode = argv[1];
    if (mode == "--source")
      std::cout << rc::transcribe(argv[2], engine).dump() << "\n";
    else if (mode == "--socket")
      rc::serve(argv[2], engine);
    else
      throw std::runtime_error("unknown mode");
    return 0;
  } catch (const std::exception& e) {
    std::cerr << "native ASR failed: " << e.what() << "\n";
    return 1;
  }
}
