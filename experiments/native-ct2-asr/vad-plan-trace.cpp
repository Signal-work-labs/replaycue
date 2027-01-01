// Research-only numeric VAD plan trace. Mirrors the fixed multilingual-English
// plan at 9af1099, does not transcribe or publish speaker names.
#include "engine.hpp"
#include <array>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
int main(int argc,char** argv) {
  if (argc!=3) return 2;
  std::ifstream in(argv[1],std::ios::binary);
  std::array<unsigned char,44> h{};
  in.read(reinterpret_cast<char*>(h.data()),h.size());
  auto u16=[](const unsigned char* p){return uint16_t(p[0]) | uint16_t(p[1])<<8;};
  auto u32=[](const unsigned char* p){return uint32_t(p[0]) | uint32_t(p[1])<<8 | uint32_t(p[2])<<16 | uint32_t(p[3])<<24;};
  rc::require(in.gcount()==44 && std::memcmp(h.data(),"RIFF",4)==0 &&
    std::memcmp(h.data()+8,"WAVEfmt ",8)==0 && std::memcmp(h.data()+36,"data",4)==0 &&
    u32(h.data()+16)==16 && u16(h.data()+20)==1 && u16(h.data()+22)==1 &&
    u32(h.data()+24)==16000 && u16(h.data()+34)==16,"canonical fixture");
  uint32_t bytes=u32(h.data()+40);
  rc::require(bytes>0 && bytes<=120u*16000*2 && bytes%2==0,"bounded fixture");
  std::vector<unsigned char> pcm(bytes);in.read(reinterpret_cast<char*>(pcm.data()),bytes);
  rc::require(in.gcount()==bytes,"truncated fixture");
  rc::Samples audio(bytes/2);
  for(size_t i=0;i<audio.size();++i) audio[i]=int16_t(u16(pcm.data()+2*i))/32768.f;
  rc::Vad vad(argv[2]);auto p=vad.probabilities(audio);
  auto raw=rc::spans(p,audio.size());
  std::vector<rc::Span> combined;
  for(auto [a,b]:raw) {
    if(!combined.empty()&&a-combined.back().second<=rc::rate*5/4&&b-combined.back().first<=rc::max_clip)
      combined.back().second=b;
    else combined.emplace_back(a,b);
  }
  rc::json result={{"raw_spans",raw},{"combined_spans",combined},{"plan",rc::json::array()}};
  for(auto c:rc::chunks(combined,p))result["plan"].push_back({c.start,c.end,c.core_start,c.core_end});
  std::cout<<result.dump()<<std::endl;
}
