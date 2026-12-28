#pragma once

#include <cmath>
#include <cstddef>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace rc {
// Exact token layout of the SHA-256-pinned Collabora Hindi conversion only.
constexpr std::size_t hindi_eot = 50257;
constexpr std::size_t hindi_first_timestamp = 50364;
constexpr std::size_t hindi_last_timestamp = 51864;
// The terminal marker often lands a few ticks past the end of a VAD-cut clip
// (0.07 s observed on real conversational speech). It is only a cross-check:
// word timing comes from alignment, which stays bounded by the clip.
constexpr double hindi_terminal_overshoot = .5;

// CT2's no-timestamp prompt does not mask timestamps. The pinned model emits
// text plus a terminal timestamp and sometimes identical adjacent timestamp
// pairs between nonempty text spans. Parse only that observed grammar. Every
// text token is retained; unknown controls, lone interior timestamps, gaps,
// reversed markers, and missing terminal boundaries fail closed. Word timing
// continues to come from independent CT2 alignment, not these model markers.
inline std::optional<double> take_hindi_terminal_timestamp(
    std::vector<std::size_t>& ids, double clip_seconds) {
  if (ids.empty() || !std::isfinite(clip_seconds) || clip_seconds <= 0)
    throw std::invalid_argument("invalid Hindi token sequence or duration");
  std::vector<std::size_t> text;
  text.reserve(ids.size());
  std::size_t span_start = 0;
  double previous = 0;
  bool saw_timestamp = false;
  std::optional<double> end;
  for (std::size_t i = 0; i < ids.size(); ++i) {
    const auto id = ids[i];
    if (id < hindi_eot) {
      text.push_back(id);
      continue;
    }
    if (text.size() == span_start ||
        id < hindi_first_timestamp || id > hindi_last_timestamp)
      throw std::invalid_argument("unexpected Hindi generated special token ID " +
                                  std::to_string(id));
    const double timestamp = double(id - hindi_first_timestamp) / 50.0;
    if (timestamp <= previous)
      throw std::invalid_argument("Hindi timestamp reversed");
    // Timestamp tokens are 20 ms ticks; interior markers use the existing
    // alignment tolerance, the terminal one the observed overshoot bound.
    if (timestamp > clip_seconds + (i + 1 == ids.size() ? hindi_terminal_overshoot : .04))
      throw std::invalid_argument("Hindi timestamp outside clip");
    saw_timestamp = true;
    if (i + 1 == ids.size()) {
      end = timestamp;
    } else {
      // Equal end/start markers identify contiguous spans. A different next
      // timestamp is not the observed format; do not guess across a gap.
      if (i + 2 >= ids.size() || ids[i + 1] != id || ids[i + 2] >= hindi_eot)
        throw std::invalid_argument("invalid Hindi interior timestamp pair");
      ++i;
      span_start = text.size();
      previous = timestamp;
    }
  }
  if (text.empty() || (saw_timestamp && !end))
    throw std::invalid_argument("missing Hindi terminal boundary");
  ids.swap(text);
  return end;
}
}  // namespace rc
