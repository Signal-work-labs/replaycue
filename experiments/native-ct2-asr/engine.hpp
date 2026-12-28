#pragma once
#include <utf8proc.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <complex>
#include <cstdint>
#include <cstdlib>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <limits>
#include <map>
#include <nlohmann/json.hpp>
#include <numeric>
#include <stdexcept>
#include <string>
#include <tuple>
#include <vector>

#include "ctranslate2/models/whisper.h"
#include "onnxruntime_cxx_api.h"
#include "hindi-terminal.hpp"
#include "meeting-context.hpp"
namespace rc {
using json = nlohmann::json;
constexpr int rate = 16000, max_clip = 28 * rate, max_core = 24 * rate,
              context = 2 * rate, window = 512, max_samples = 600 * rate;
constexpr double pi = 3.14159265358979323846;
using Samples = std::vector<float>;
struct Invalid : std::runtime_error {
  using std::runtime_error::runtime_error;
};
inline bool confidence_diagnostics_enabled() {
  const char* value=std::getenv("REPLAYCUE_ENGINE_DIAGNOSTIC");
  return value && std::string(value)=="1";
}
struct SpeechUncertain : Invalid {
  SpeechUncertain() : Invalid("speech and ASR disagree") {}
};
struct NoSpeech : Invalid {
  NoSpeech() : Invalid("no speech") {}
};
inline void require(bool ok, const char* why) {
  if (!ok) throw Invalid(why);
}
inline Samples resample(const Samples& in, int hz) {
  require(!in.empty() && hz >= 8000 && hz <= 96000, "invalid rate");
  if (hz == rate) return in;
  size_t n = std::llround(double(in.size()) * rate / hz);
  require(n > 0 && n <= max_samples, "invalid resampled length");
  Samples out(n);
  double cutoff = std::min(1.0, double(rate) / hz) * .94;
  for (size_t i = 0; i < n; i++) {
    double p = i * (double(hz) / rate), sum = 0, weights = 0;
    int64_t base = std::floor(p);
    for (int t = -47; t <= 48; t++) {
      int64_t k = base + t;
      double d = p - k;
      if (k < 0 || k >= int64_t(in.size()) || std::abs(d) > 48) continue;
      double x = cutoff * d, sinc = x == 0 ? 1 : std::sin(pi * x) / (pi * x);
      double w = cutoff * sinc * (.5 + .5 * std::cos(pi * d / 48));
      sum += in[k] * w;
      weights += w;
    }
    require(std::isfinite(sum) && std::abs(weights) > 1e-12,
            "invalid resampler");
    out[i] = float(sum / weights);
  }
  return out;
}
// 400-point DFT via 20x20 Cooley-Tukey. Stable double arithmetic, fixed shape.
inline Samples features(const Samples& clip) {
  require(!clip.empty() && clip.size() <= max_clip, "invalid feature clip");
  static const auto tw20 = []() {
    std::array<std::complex<double>, 400> t{};
    for (int k = 0; k < 20; k++)
      for (int n = 0; n < 20; n++)
        t[k * 20 + n] = std::polar(1.0, -2 * pi * k * n / 20);
    return t;
  }();
  static const auto tw400 = []() {
    std::array<std::complex<double>, 400> t{};
    for (int i = 0; i < 400; i++) t[i] = std::polar(1.0, -2 * pi * i / 400);
    return t;
  }();
  static const auto hann = []() {
    std::array<float, 400> a{};
    for (int i = 0; i < 400; i++)
      a[i] = float(.5 - .5 * std::cos(2 * pi * i / 400));
    return a;
  }();
  static const auto mel = []() {
    std::array<std::vector<std::pair<int, float>>, 80> weights{};
    std::array<double, 82> hz{};
    for (int i = 0; i < 82; i++) {
      double m = i * (15 + 27 * std::log(8.) / std::log(6.4)) / 81;
      hz[i] =
          m < 15 ? m * 200 / 3 : 1000 * std::exp((m - 15) * std::log(6.4) / 27);
    }
    for (int i = 0; i < 80; i++)
      for (int k = 0; k <= 200; k++) {
        double f = k * 40.0;
        double w =
            std::max(0., std::min((f - hz[i]) / (hz[i + 1] - hz[i]),
                                  (hz[i + 2] - f) / (hz[i + 2] - hz[i + 1]))) *
            2 / (hz[i + 2] - hz[i]);
        if (w > 0) weights[i].emplace_back(k, float(w));
      }
    return weights;
  }();
  Samples out(80 * 3000);
  float max = -std::numeric_limits<float>::infinity();
  for (int frame = 0; frame < 3000; frame++) {
    std::array<float, 400> x{};
    for (int n = 0; n < 400; n++) {
      int j = frame * 160 + n - 200;
      if (j < 0) j = -j;
      if (j >= 480000) j = 2 * 479999 - j;
      if (j < int(clip.size())) x[n] = clip[j] * hann[n];
    }
    std::array<std::complex<double>, 400> stage{};
    for (int a = 0; a < 20; a++)
      for (int b = 0; b < 20; b++) {
        std::complex<double> v{};
        for (int n = 0; n < 20; n++)
          v += double(x[a + 20 * n]) * tw20[b * 20 + n];
        stage[a * 20 + b] = v * tw400[a * b];
      }
    std::array<float, 201> power{};
    for (int k = 0; k <= 200; k++) {
      int b = k % 20, c = k / 20;
      std::complex<double> v{};
      for (int a = 0; a < 20; a++) v += stage[a * 20 + b] * tw20[c * 20 + a];
      power[k] = float(std::norm(v));
    }
    for (int m = 0; m < 80; m++) {
      float sum = 0;
      for (auto [k, w] : mel[m]) sum += w * power[k];
      float v = std::log10(std::max(sum, 1e-10f));
      out[m * 3000 + frame] = v;
      max = std::max(max, v);
    }
  }
  for (float& v : out) v = (std::max(v, max - 8) + 4) / 4;
  return out;
}
class Vad {
  Ort::Env env{ORT_LOGGING_LEVEL_ERROR, "native-vad"};
  Ort::SessionOptions opts;
  Ort::Session session{nullptr};
  Ort::MemoryInfo mem =
      Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);

 public:
  explicit Vad(const std::string& path) {
    env.DisableTelemetryEvents();
    opts.SetIntraOpNumThreads(1);
    opts.SetInterOpNumThreads(1);
    opts.DisableCpuMemArena();
    session = Ort::Session(env, path.c_str(), opts);
  }
  Samples probabilities(const Samples& audio) {
    require(!audio.empty() && audio.size() <= max_samples, "invalid VAD input");
    std::array<float, 256> state{};
    std::array<float, 576> input{};
    std::array<int64_t, 2> ish{1, 576};
    std::array<int64_t, 3> ssh{2, 1, 128};
    int64_t sr = rate;
    const char* names[] = {"input", "state", "sr"};
    const char* outputs[] = {"output", "stateN"};
    Samples probs;
    for (size_t off = 0; off < audio.size(); off += window) {
      std::fill(input.begin() + 64, input.end(), 0.f);
      std::copy_n(audio.begin() + off,
                  std::min<size_t>(window, audio.size() - off),
                  input.begin() + 64);
      std::array<Ort::Value, 3> in{
          Ort::Value::CreateTensor<float>(mem, input.data(), input.size(),
                                          ish.data(), ish.size()),
          Ort::Value::CreateTensor<float>(mem, state.data(), state.size(),
                                          ssh.data(), ssh.size()),
          Ort::Value::CreateTensor<int64_t>(mem, &sr, 1, nullptr, 0)};
      auto out = session.Run(Ort::RunOptions{nullptr}, names, in.data(),
                             in.size(), outputs, 2);
      auto a = out[0].GetTensorTypeAndShapeInfo();
      auto b = out[1].GetTensorTypeAndShapeInfo();
      require(a.GetShape() == std::vector<int64_t>({1, 1}) &&
                  b.GetShape() == std::vector<int64_t>({2, 1, 128}) &&
                  a.GetElementType() == ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT &&
                  b.GetElementType() == ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT,
              "invalid VAD output");
      float p = *out[0].GetTensorData<float>();
      require(std::isfinite(p) && p >= 0 && p <= 1, "invalid VAD probability");
      probs.push_back(p);
      std::copy_n(out[1].GetTensorData<float>(), state.size(), state.begin());
      for (float v : state) require(std::isfinite(v), "nonfinite VAD state");
      std::copy(input.end() - 64, input.end(), input.begin());
    }
    return probs;
  }
};
inline std::vector<Span> spans(const Samples& probs, int length) {
  int start = -1, end = -1;
  std::vector<Span> raw, merged;
  for (int i = 0; i < int(probs.size()); i++) {
    int at = i * window;
    float v = probs[i];
    if (v >= .5) {
      if (start < 0) start = at;
      end = -1;
    } else if (start >= 0 && v < .35) {
      if (end < 0) end = at;
      if (at - end >= 5600) {
        if (end - start >= 1600)
          raw.emplace_back(std::max(0, start - 4000),
                           std::min(length, end + 4000));
        start = end = -1;
      }
    }
  }
  if (start >= 0 && length - start >= 1600)
    raw.emplace_back(std::max(0, start - 4000),
                     std::min(length, (end >= 0 ? end : length) + 4000));
  for (auto [a, b] : raw) {
    if (!merged.empty() && a <= merged.back().second)
      merged.back().second = std::max(merged.back().second, b);
    else if (b > a)
      merged.emplace_back(a, b);
  }
  return merged;
}
inline std::vector<Chunk> chunks(const std::vector<Span>& ranges,
                                 const Samples& probs) {
  std::vector<Chunk> out;
  for (auto [l, r] : ranges) {
    if (r - l <= max_clip) {
      out.push_back({l, r, l, r});
      continue;
    }
    int cur = l;
    while (r - cur > max_core) {
      int limit = std::min(cur + max_core, r - rate * 6);
      int lo = (std::max(cur + window, limit - context) + window - 1) / window,
          hi = limit / window;
      int cut = limit;
      if (hi > lo)
        cut = int(std::min_element(probs.begin() + lo, probs.begin() + hi + 1) -
                  probs.begin()) *
              window;
      out.push_back(
          {std::max(l, cur - context), std::min(r, cut + context), cur, cut});
      cur = cut;
    }
    if (cur < r) out.push_back({std::max(l, cur - context), r, cur, r});
  }
  return out;
}
inline std::vector<int32_t> codepoints(const std::string& text) {
  std::vector<int32_t> out;
  size_t i = 0;
  while (i < text.size()) {
    int32_t c;
    auto n = utf8proc_iterate(reinterpret_cast<const uint8_t*>(text.data() + i),
                              text.size() - i, &c);
    if (n < 0 || c == 0xfffd) throw Invalid("invalid UTF-8");
    out.push_back(c);
    i += n;
  }
  return out;
}
inline bool whitespace(int32_t c) {
  return (c >= 9 && c <= 13) || (c >= 28 && c <= 32) || c == 0x85 ||
         c == 0xa0 || c == 0x1680 || (c >= 0x2000 && c <= 0x200a) ||
         c == 0x2028 || c == 0x2029 || c == 0x202f || c == 0x205f ||
         c == 0x3000;
}
struct Group {
  size_t begin, end;
  std::string text;
};
class Tokenizer {
  std::vector<std::string> bytes;

 public:
  size_t eot, sot, no_ts;
  size_t en, hi, transcribe;
  std::map<std::string, size_t> language_tokens;
  bool hindi_terminal_tokens = false;
  explicit Tokenizer(const std::string& vocab, bool multilingual)
      : eot(multilingual ? 50257 : 50256), sot(eot + 1),
        no_ts(sot + 105), en(sot + 1), hi(sot + 18),
        transcribe(sot + 101) {
    std::map<int32_t, int> reverse;
    std::array<bool, 256> present{};
    for (int i = 0; i < 256; i++)
      if ((i >= 33 && i <= 126) || (i >= 161 && i <= 172) ||
          (i >= 174 && i <= 255)) {
        present[i] = true;
        reverse[i] = i;
      }
    int next = 256;
    for (int i = 0; i < 256; i++)
      if (!present[i]) reverse[next++] = i;
    std::ifstream f(vocab);
    require(bool(f), "missing vocabulary");
    std::vector<std::string> json_vocab;
    if (std::filesystem::path(vocab).extension() == ".json") {
      auto rows=json::parse(f);
      require(rows.is_array() && rows.size()==51865,"unexpected JSON vocabulary size");
      json_vocab=rows.get<std::vector<std::string>>();
      // Verify the exact timestamp layout before enabling the model-specific
      // terminal-token interpretation. Other profiles remain fail-closed.
      require(multilingual && eot == hindi_eot &&
                  json_vocab.size() == hindi_last_timestamp + 1,
              "unexpected Hindi vocabulary");
      for (size_t id = hindi_first_timestamp; id <= hindi_last_timestamp; ++id) {
        const auto cs = (id - hindi_first_timestamp) * 2;
        const auto fraction = std::to_string(100 + cs % 100).substr(1);
        require(json_vocab.at(id) ==
                    "<|" + std::to_string(cs / 100) + "." + fraction + "|>",
                "unexpected Hindi timestamp vocabulary");
      }
      hindi_terminal_tokens = true;
    }
    size_t position=0;
    auto next_token=[&](std::string& line) {
      if(json_vocab.empty())return bool(std::getline(f,line));
      if(position>=json_vocab.size())return false;
      line=json_vocab[position++];return true;
    };
    std::string line;
    while (bytes.size() < eot && next_token(line)) {
      std::string token;
      for (auto c : codepoints(line)) {
        auto it = reverse.find(c);
        require(it != reverse.end(), "unexpected vocabulary encoding");
        token.push_back(char(it->second));
      }
      require(!token.empty() || (multilingual && bytes.size() == eot - 1),
              "unexpected empty token");
      bytes.push_back(std::move(token));
    }
    require(bytes.size() == eot, "unexpected vocabulary size");
    std::map<size_t, std::string> special{
        {eot, "<|endoftext|>"}, {sot, "<|startoftranscript|>"},
        {no_ts, "<|notimestamps|>"}, {en, "<|en|>"},
        {hi, "<|hi|>"}, {transcribe, "<|transcribe|>"}};
    for (size_t id = eot; id <= no_ts; ++id) {
      require(next_token(line), "truncated vocabulary");
      auto it = special.find(id);
      require(it == special.end() || it->second == line,
              "unexpected special token");
      // The model's SHA-256-pinned vocabulary determines token IDs. Do not
      // extrapolate IDs from language codes or accept arbitrary special tokens.
      if (multilingual && id > sot && id <= sot + 99) {
        require(line.size() >= 6 && line.size() <= 7 &&
                    line.substr(0, 2) == "<|" && line.substr(line.size()-2) == "|>",
                "invalid language token");
        auto code = line.substr(2, line.size()-4);
        require(std::all_of(code.begin(), code.end(), [](char c) { return c >= 'a' && c <= 'z'; })
                    && language_tokens.emplace(code, id).second,
                "duplicate or invalid language code");
      }
    }
    if (multilingual)
      require(language_tokens.size() == 99 && language_tokens.at("en") == en &&
                  language_tokens.at("hi") == hi, "unexpected language vocabulary");
  }
  size_t language_id(const std::string& code) const {
    auto it = language_tokens.find(code);
    require(it != language_tokens.end(), "unsupported model language");
    return it->second;
  }
  std::string detected_code(const std::string& token) const {
    require(token.size() >= 6 && token.size() <= 7 &&
                token.substr(0, 2) == "<|" && token.substr(token.size()-2) == "|>",
            "invalid detected language token");
    auto code = token.substr(2, token.size()-4);
    language_id(code);
    return code;
  }
  std::vector<Group> groups(const std::vector<size_t>& ids, bool unicode_units = false) {
    std::vector<Group> out;
    std::string pending;
    size_t begin = 0;
    for (size_t i = 0; i < ids.size(); i++) {
      if (ids[i] >= eot)
        throw Invalid("unexpected generated special token ID " + std::to_string(ids[i]));
      pending += bytes[ids[i]];
      std::vector<int32_t> cps;
      try {
        cps = codepoints(pending);
      } catch (const Invalid&) {
        require(i + 1 - begin <= 16, "ambiguous Unicode boundary");
        continue;
      }
      if (cps.empty()) {
        require(i + 1 - begin <= 16, "ambiguous empty token boundary");
        continue;
      }
      // Standalone whitespace is not a timed word. Keep it with the next
      // decoded text, preserving source bytes and token alignment.
      if (std::all_of(cps.begin(), cps.end(), whitespace)) {
        require(i + 1 - begin <= 16, "ambiguous whitespace boundary");
        continue;
      }
      auto cat = utf8proc_category(cps[0]);
      bool combining = cat == UTF8PROC_CATEGORY_MN || cat == UTF8PROC_CATEGORY_MC || cat == UTF8PROC_CATEGORY_ME;
      if (whitespace(cps[0]) || out.empty() || (unicode_units && !combining))
        out.push_back({begin, i + 1, pending});
      else {
        out.back().end = i + 1;
        out.back().text += pending;
      }
      pending.clear();
      begin = i + 1;
    }
    if (!pending.empty()) {
      auto tail = codepoints(pending);
      require(!out.empty() && std::all_of(tail.begin(), tail.end(), whitespace), "incomplete token decode");
      out.back().end = ids.size();
      out.back().text += pending;
      pending.clear(); begin = ids.size();
    }
    require(pending.empty() && begin == ids.size(), "incomplete token decode");
    return out;
  }
};
struct Word {
  double start, end;
  std::string text;
  int speaker = 1;
};
inline std::string normalized(const std::string& s) {
  uint8_t* raw = nullptr;
  auto n =
      utf8proc_map(reinterpret_cast<const uint8_t*>(s.data()), s.size(), &raw,
                   utf8proc_option_t(UTF8PROC_STABLE | UTF8PROC_COMPOSE |
                                     UTF8PROC_CASEFOLD));
  if (n < 0) throw Invalid("Unicode normalization");
  std::string text(reinterpret_cast<char*>(raw), n);
  free(raw);
  std::string out;
  for (auto c : codepoints(text)) {
    auto cat = utf8proc_category(c);
    if ((cat >= UTF8PROC_CATEGORY_LU && cat <= UTF8PROC_CATEGORY_NO) ||
        c == 39) {
      uint8_t b[4];
      auto count = utf8proc_encode_char(c, b);
      out.append(reinterpret_cast<char*>(b), count);
    }
  }
  return out;
}
inline void join(std::vector<Word>& words, const std::vector<Word>& clip,
                 int seam, int prev, int start) {
  if (words.empty() || start >= prev) {
    if (!words.empty() && !clip.empty())
      require(clip.front().start >= words.back().end - .002,
              "overlapping words");
    words.insert(words.end(), clip.begin(), clip.end());
    return;
  }
  std::vector<std::tuple<double, size_t, size_t>> matches;
  for (size_t i =
           std::max<size_t>(1, words.size() > 100 ? words.size() - 100 : 1);
       i < words.size(); i++) {
    if (words[i - 1].start < double(start) / rate ||
        words[i].end > double(prev) / rate)
      continue;
    for (size_t j = 1; j < clip.size(); j++) {
      if (clip[j].end > double(prev) / rate) break;
      bool agree = true;
      for (int d = 0; d < 2; d++) {
        auto& a = words[i - d];
        auto& b = clip[j - d];
        auto n = normalized(a.text);
        if (n.empty() || n != normalized(b.text) ||
            std::abs(a.start - b.start) > .5 || std::abs(a.end - b.end) > .5)
          agree = false;
      }
      if (agree && j + 1 < clip.size() &&
          clip[j + 1].start >= words[i].end - .002)
        matches.emplace_back(std::abs(words[i].end - double(seam) / rate), i,
                             j);
    }
  }
  require(!matches.empty(), "ambiguous alignment");
  auto [_, i, j] = *std::min_element(matches.begin(), matches.end());
  words.resize(i + 1);
  words.insert(words.end(), clip.begin() + j + 1, clip.end());
}
class Engine {
  static ctranslate2::ReplicaPoolConfig cfg() {
    ctranslate2::ReplicaPoolConfig c;
    c.num_threads_per_replica = 4;
    return c;
  }

 public:
  Vad vad;
  Tokenizer tokenizer;
  ctranslate2::models::Whisper model;
  std::string language;
  Engine(const std::string& dir, const std::string& v, bool multilingual,
         const std::string& lang, bool json_vocab=false)
      : vad(v),
        tokenizer(dir + (json_vocab?"/vocabulary.json":"/vocabulary.txt"), multilingual),
        model(dir, ctranslate2::Device::CPU, ctranslate2::ComputeType::INT8,
              {0}, false, cfg()), language(lang) {
    require(model.is_multilingual() == multilingual && model.n_mels() == 80,
            "unexpected model");
    if (multilingual && lang != "auto") tokenizer.language_id(lang);
    else if (!multilingual) require(lang == "en", "English-only model requires en");
  }
  std::vector<Word> words(const Samples& audio, std::vector<UnclearInterval>* unclear=nullptr) {
    auto probs = vad.probabilities(audio);
    auto ranges = spans(probs, audio.size());
    // Short pauses between words should not force separate language decisions.
    // Merge only nearby speech spans for multilingual inference; keep the
    // established English-only path and long-silence boundaries unchanged.
    if (model.is_multilingual()) {
      std::vector<Span> combined;
      for (auto [start, end] : ranges) {
        if (!combined.empty() && start - combined.back().second <= rate * 5 / 4 &&
            end - combined.back().first <= max_clip)
          combined.back().second = end;
        else combined.emplace_back(start, end);
      }
      ranges = std::move(combined);
    }
    // Preserve the original decode on all recordings that already succeed.
    // Only a confidence-related rejection may trigger a single bounded alternate
    // plan for standard multilingual speech; no English or dedicated Hindi change.
    try {
      return decode(audio, probs, ranges, false, nullptr);
    } catch (const SpeechUncertain&) {
      if (model.is_multilingual() && !tokenizer.hindi_terminal_tokens)
        return decode(audio, probs, group_brief_speech(ranges, rate, max_clip), true, unclear);
      if (!unclear) throw;
      // Other models retain their original confidence policy. Only the typed
      // gap fallback is enabled for a partial-capable mono V3 recording.
      return decode(audio, probs, ranges, false, unclear);
    }
  }

 private:
  std::vector<Word> decode(const Samples& audio, const Samples& probs,
                           const std::vector<Span>& ranges, bool recovery, std::vector<UnclearInterval>* unclear) {
    auto plan = chunks(ranges, probs);
    std::vector<Word> out;
    int prev = 0;
    for (size_t chunk_index=0; chunk_index<plan.size(); ++chunk_index) {
      const auto original=plan[chunk_index];
      auto c=original;
      for (int attempt=0; attempt<3; ++attempt) {
      Samples clip(audio.begin() + c.start, audio.begin() + c.end);
      auto feats = features(clip);
      ctranslate2::StorageView mel({1, 80, 3000}, feats);
      auto enc = model.encode(mel, false).get();
      ctranslate2::models::WhisperOptions opts;
      opts.beam_size = attempt==2 ? 10 : 5;
      opts.return_no_speech_prob = true;
      opts.return_scores = true;  // length-normalised: the average token log-probability
      std::vector<size_t> prompt{tokenizer.sot};
      std::string detected = language;
      if (model.is_multilingual()) {
        if (language == "auto") {
          auto choices = model.detect_language(enc)[0].get();
          require(!choices.empty() && std::isfinite(choices[0].second) &&
                      choices[0].second >= .5,
                  "uncertain detected language");
          detected = tokenizer.detected_code(choices[0].first);
        }
        prompt.push_back(tokenizer.language_id(detected));
        prompt.push_back(tokenizer.transcribe);
      }
      auto generation_prompt = prompt;
      generation_prompt.push_back(tokenizer.no_ts);
      auto generated = model.generate(enc,
          std::vector<std::vector<size_t>>{generation_prompt}, opts)[0].get();
      require(generated.sequences_ids.size() == 1, "invalid generation");
      auto tokens = generated.sequences_ids[0];
      if (!tokens.empty() && tokens.back() == tokenizer.eot) tokens.pop_back();
      std::optional<double> terminal;
      if (tokenizer.hindi_terminal_tokens)
        terminal = take_hindi_terminal_timestamp(tokens, double(clip.size()) / rate);
      // Whisper's own rule: no-speech only when that probability is high AND the
      // transcript is unconfident. Confident Hindi conversation can score .6-.7.
      // In recovery only: retry an isolated ambiguous short burst in bounded
      // unused context, then try one deterministic wider beam. Every
      // regenerated word must still pass the original confidence/alignment
      // checks below; no audio is silently discarded on a failed retry.
      bool uncertain = tokens.empty() || (std::isfinite(generated.no_speech_prob) &&
          generated.scores.size() == 1 && std::isfinite(generated.scores[0]) &&
          generated.no_speech_prob > .6 && generated.scores[0] < -1.0);
      if (uncertain && confidence_diagnostics_enabled()) {
        double peak=0; int high=0, total=0;
        for (int i=c.start/window; i<int(probs.size()) && i*window<c.end; ++i) {
          peak=std::max(peak,double(probs[i])); high+=probs[i]>=.5; ++total;
        }
        // Numeric diagnostic only; never print generated tokens, text, filenames,
        // prompts, model paths or user data. Off by default in app/worker.
        std::fprintf(stderr,"RC_CONFIDENCE recovery=%d attempt=%d beam=%zu chunk=%zu start=%.3f end=%.3f core_start=%.3f core_end=%.3f tokens=%zu no_speech=%.6f score=%.6f vad_peak=%.6f high=%d frames=%d\n",
                     int(recovery),attempt,size_t(opts.beam_size),chunk_index,double(c.start)/rate,double(c.end)/rate,
                     double(c.core_start)/rate,double(c.core_end)/rate,tokens.size(),double(generated.no_speech_prob),
                     generated.scores.size()==1?double(generated.scores[0]):0.,peak,high,total);
      }
      if (uncertain && recovery && attempt == 0) {
        const int next = chunk_index+1<plan.size()?plan[chunk_index+1].start:int(audio.size());
        if (auto expanded=retry_brief_speech(c,prev,next,rate,max_clip)) {
          c=*expanded;
          continue;
        }
      }
      require(std::isfinite(generated.no_speech_prob) && generated.scores.size() == 1 &&
                  std::isfinite(generated.scores[0]), "invalid generation confidence");
      if (uncertain && recovery && attempt<2) {
        // No threshold change: a wider beam must yield valid confidence and
        // alignment or the recording is still rejected. No repeat on success.
        attempt=1;
        continue;
      }
      if (uncertain) {
        const int next=chunk_index+1<plan.size()?plan[chunk_index+1].start:int(audio.size());
        if (!unclear || !can_mark_unclear(original,prev,next,rate) ||
            unclear->size()>=max_unclear_intervals) throw SpeechUncertain();
        // Record the actual speech core, not the borrowed context. Never emit
        // untrusted tokens, never lower the confidence gate, never infer silence.
        unclear->push_back({double(original.start)/rate,double(original.end)/rate});
        prev=original.end;
        break;
      }
      // Match the established Whisper Unicode-unit policy for scripts that
      // do not consistently use spaces. This is not linguistic segmentation.
      bool unicode_units = detected == "zh" || detected == "ja" || detected == "th" ||
          detected == "lo" || detected == "my" || detected == "yue";
      auto groups = tokenizer.groups(tokens, unicode_units);
      auto result =
          model
              .align(enc, prompt, {tokens},
                     {std::min<size_t>(3000, (clip.size() + 159) / 160)}, 7)[0]
              .get();
      std::map<size_t, double> jumps;
      for (auto [id, f] : result.alignments) {
        require(id >= 0 && f >= 0, "invalid alignment");
        jumps.try_emplace(id, f * .02);
      }
      for (size_t i = 0; i <= tokens.size(); i++)
        require(jumps.count(i), "incomplete alignment");
      std::vector<Word> w;
      for (auto& g : groups) {
        double a = double(c.start) / rate + jumps.at(g.begin),
               b = double(c.start) / rate + jumps.at(g.end);
        require(a >= double(c.start) / rate && a < double(c.end) / rate &&
                    b >= a && b <= double(c.end) / rate + .04 &&
                    (w.empty() || a >= w.back().end - .002),
                "alignment outside bounds");
        w.push_back(
            {std::round(a * 1000) / 1000,
             std::round(std::min(b, double(c.end) / rate) * 1000) / 1000,
             g.text});
      }
      if (terminal)
        require(!w.empty() &&
                    w.back().end <= double(c.start) / rate + *terminal + .04,
                "Hindi terminal timestamp and word alignment disagree");
      join(out, w, c.core_start, prev, c.start);
      require(out.size() <= 100000, "word limit");
      prev = c.end;
      break;
      }
    }
    return out;
  }
};
}  // namespace rc
