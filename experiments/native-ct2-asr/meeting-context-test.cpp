#include "meeting-context.hpp"
#include <cassert>
#include <iostream>
int main() {
  using namespace rc;
  const int rate=100,max_clip=2800;
  auto grouped=group_brief_speech({{0,500},{630,700},{1100,1600},{1700,1800}}, rate,max_clip);
  assert((grouped==std::vector<Span>{{0,700},{1100,1800}}));
  auto far=group_brief_speech({{0,100},{1000,1500}},rate,max_clip);
  assert((far==std::vector<Span>{{0,100},{1000,1500}}));
  auto too_large=group_brief_speech({{0,2700},{2750,2950}},rate,max_clip);
  assert((too_large==std::vector<Span>{{0,2700},{2750,2950}}));
  auto chained=group_brief_speech({{0,100},{200,300},{420,500}},rate,max_clip);
  assert((chained==std::vector<Span>{{0,500}}));
  auto retry=retry_brief_speech({600,680,600,680}, 400,900,rate,max_clip);
  assert(retry && retry->start==400 && retry->end==900 && retry->core_start==400 && retry->core_end==900);
  assert(!retry_brief_speech({600,680,600,680},601,900,rate,max_clip));
  assert(!retry_brief_speech({600,680,600,680},400,679,rate,max_clip));
  assert(!retry_brief_speech({600,680,610,680},400,900,rate,max_clip));
  assert(!retry_brief_speech({600,900,600,900},400,1100,rate,max_clip));
  assert(!retry_brief_speech({600,680,600,680},600,680,rate,max_clip));
  auto cap=retry_brief_speech({1000,1080,1000,1080},0,5000,rate,max_clip);
  assert(cap && cap->start==200 && cap->end==1880);
  assert(!retry_brief_speech({1000,1080,1000,1080},0,5000,rate,1000));
  assert(can_mark_unclear({600,680,600,680},400,900,rate));
  assert(!can_mark_unclear({600,680,610,680},400,900,rate));
  assert(!can_mark_unclear({600,1000,600,1000},400,1100,rate));
  assert(!can_mark_unclear({600,680,600,680},601,900,rate));
  assert(!can_mark_unclear({600,680,600,680},400,679,rate));
  std::cout<<"Meeting context and explicit gap bounds: 17 checks passed\n";
}
