#pragma once
// Pure time-bound policies for short multilingual speech bursts. No confidence
// thresholds, VAD decisions or transcript text are changed by these helpers.
#include <algorithm>
#include <cstddef>
#include <limits>
#include <optional>
#include <utility>
#include <vector>
namespace rc {
using Span = std::pair<int, int>;
struct Chunk { int start, end, core_start, core_end; };
struct UnclearInterval { double start, end; };
constexpr std::size_t max_unclear_intervals = 256;
// Only an isolated, bounded owned core may become an explicit gap. A chunk
// involved in a seam, an invalid timestamp or an ambiguous long span fails.
inline bool can_mark_unclear(Chunk c, int previous_end, int next_start, int sample_rate) {
  return c.start==c.core_start && c.end==c.core_end && c.start>=0 &&
         c.end>c.start && c.end-c.start<=3*sample_rate && previous_end<=c.start && next_start>=c.end;
}
inline std::vector<Span> group_brief_speech(std::vector<Span> spans, int sample_rate, int max_clip_samples) {
  const int brief = 3*sample_rate, gap = 4*sample_rate;
  const int unavailable = std::numeric_limits<int>::max();
  for (std::size_t i=0; i<spans.size();) {
    auto [a,b]=spans[i];
    if (b-a >= brief) { ++i; continue; }
    int left = i > 0 ? a-spans[i-1].second : unavailable;
    int right = i+1 < spans.size() ? spans[i+1].first-b : unavailable;
    if (i>0 && b-spans[i-1].first>max_clip_samples) left=unavailable;
    if (i+1<spans.size() && spans[i+1].second-a>max_clip_samples) right=unavailable;
    if (left<=right && left<=gap) {
      spans[i-1].second=b; spans.erase(spans.begin()+i); --i;
    } else if (right<=gap) {
      spans[i].second=spans[i+1].second; spans.erase(spans.begin()+i+1);
    } else ++i;
  }
  return spans;
}
// Only expand an isolated short chunk into its unused neighboring gaps. An
// ambiguous long-window seam may not be retried by this path. Preserve both
// previous and next chunk exactly; never exceed the model window.
inline std::optional<Chunk> retry_brief_speech(Chunk c, int previous_end, int next_start,
                                              int sample_rate, int max_clip_samples) {
  if (c.start!=c.core_start || c.end!=c.core_end || c.end-c.start>=3*sample_rate ||
      c.start<0 || c.end<=c.start || previous_end>c.start || next_start<c.end) return {};
  const int left=std::max(previous_end,c.start-8*sample_rate);
  const int right=std::min(next_start,c.end+8*sample_rate);
  if (left>c.start || right<c.end || right-left<=c.end-c.start || right-left>max_clip_samples)
    return {};
  return Chunk{left,right,left,right};
}
}  // namespace rc
