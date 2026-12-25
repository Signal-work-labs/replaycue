// Bounded, per-recording, anonymous speaker clustering. No speaker identities
// or embeddings leave this process. Uncertain clusters are emitted as label 0.
#include "sherpa-onnx/c-api/c-api.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <memory>
#include <numeric>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>
namespace {
constexpr int rate=16000, context=8, max_speakers=16;
using Vec=std::vector<float>;
void check(bool ok,const char* msg){if(!ok)throw std::runtime_error(msg);}
uint32_t u32(const unsigned char*p){return uint32_t(p[0])|(uint32_t(p[1])<<8)|(uint32_t(p[2])<<16)|(uint32_t(p[3])<<24);}
uint16_t u16(const unsigned char*p){return uint16_t(p[0])|(uint16_t(p[1])<<8);}
struct Wave {
 std::ifstream f; size_t frames=0;
 explicit Wave(const std::string& path):f(path,std::ios::binary){
  namespace fs=std::filesystem;
  check(!fs::is_symlink(path)&&fs::is_regular_file(path)&&bool(f),"unsafe normalized WAV");
  unsigned char h[44];check(bool(f.read((char*)h,44)),"WAV header");
  frames=u32(h+40)/2;
  check(!memcmp(h,"RIFF",4)&&!memcmp(h+8,"WAVEfmt ",8)&&u32(h+16)==16&&u16(h+20)==1&&u16(h+22)==1&&u32(h+24)==rate&&u32(h+28)==rate*2&&u16(h+32)==2&&u16(h+34)==16&&!memcmp(h+36,"data",4)&&frames>0&&frames<=size_t(rate)*28800&&u32(h+40)==frames*2&&u32(h+4)==36+frames*2&&fs::file_size(path)==44+frames*2,"invalid normalized WAV");
 }
 Vec read(size_t first,size_t count){
  check(first<=frames&&count<=frames-first&&count<=size_t(120+2*context)*rate,"WAV range");
  f.clear();f.seekg(44+first*2);
  Vec v(count);std::array<unsigned char,65536>b{};
  for(size_t n=0;n<count;){size_t k=std::min(count-n,b.size()/2);check(bool(f.read((char*)b.data(),k*2)),"WAV truncated");for(size_t i=0;i<k;++i)v[n+i]=int16_t(u16(b.data()+2*i))/32768.f;n+=k;}
  return v;
 }
};
struct Segment {double start,end;int speaker;};
double dot(const Vec&a,const Vec&b){return std::inner_product(a.begin(),a.end(),b.begin(),0.0);}
void unit(Vec&v){double n=std::sqrt(dot(v,v));check(std::isfinite(n)&&n>1e-8,"invalid embedding");for(auto &x:v)x/=n;}
using Embed=const SherpaOnnxSpeakerEmbeddingExtractor;
Vec embedding(Embed* e,const Vec& pcm) {
 if(pcm.size()<size_t(2*rate))return {};
 std::unique_ptr<const SherpaOnnxOnlineStream,decltype(&SherpaOnnxDestroyOnlineStream)> stream(SherpaOnnxSpeakerEmbeddingExtractorCreateStream(e),SherpaOnnxDestroyOnlineStream);
 check(bool(stream),"embedding stream");
 SherpaOnnxOnlineStreamAcceptWaveform(stream.get(),rate,pcm.data(),int32_t(pcm.size()));SherpaOnnxOnlineStreamInputFinished(stream.get());
 if(!SherpaOnnxSpeakerEmbeddingExtractorIsReady(e,stream.get()))return {};
 std::unique_ptr<const float,decltype(&SherpaOnnxSpeakerEmbeddingExtractorDestroyEmbedding)> vec(SherpaOnnxSpeakerEmbeddingExtractorComputeEmbedding(e,stream.get()),SherpaOnnxSpeakerEmbeddingExtractorDestroyEmbedding);
 int dim=SherpaOnnxSpeakerEmbeddingExtractorDim(e);check(vec&&dim>0&&dim<=1024,"embedding result");
 Vec result(vec.get(),vec.get()+dim);unit(result);return result;
}
// Use only single-speaker portions of each segment, away from turn edges.
// Cap samples per speaker to 12s; never embed overlapping speech.
Vec clean_audio(const Vec&audio,const std::vector<Segment>&segs,int label){
 Vec out;out.reserve(12*rate);
 std::vector<std::pair<double,double>> own,others;
 for(auto&s:segs)(s.speaker==label?own:others).push_back({s.start,s.end});
 for(auto interval:own){
  std::vector<std::pair<double,double>> clean{{interval.first+.15,interval.second-.15}};
  for(auto o:others){
   std::vector<std::pair<double,double>> remain;
   for(auto v:clean){if(o.second<=v.first||o.first>=v.second)remain.push_back(v);else{if(v.first<o.first)remain.push_back({v.first,o.first});if(o.second<v.second)remain.push_back({o.second,v.second});}}
   clean.swap(remain);if(clean.empty())break;
  }
  for(auto v:clean){
   if(v.second-v.first<.75)continue;
   size_t a=std::min(audio.size(),size_t(std::max(0.,v.first)*rate)), b=std::min(audio.size(),size_t(std::max(0.,v.second)*rate));
   if(b<=a)continue;b=std::min(b,a+12*rate-out.size());out.insert(out.end(),audio.begin()+a,audio.begin()+b);
   if(out.size()==12*rate)return out;
  }
 }
 return out;
}
struct Cluster {Vec center;int n=1;};
// Distinct local labels cannot both take the same global label in a block.
// Conservative bounded thresholds: ambiguous links yield unknown, not a guess.
std::map<int,int> link(const std::map<int,Vec>& embeds,std::vector<Cluster>& global) {
 std::map<int,int> result;std::set<int>used;
 struct Match {double score,runner;int local,target;};
 std::vector<Match> candidates;
 size_t prior=global.size();
 for(auto&[label,v]:embeds){
  if(v.empty()){result[label]=0;continue;}
  double best=-2,second=-2;int target=-1;
  for(size_t j=0;j<prior;++j){double s=dot(v,global[j].center);if(s>best){second=best;best=s;target=int(j);}else second=std::max(second,s);}
  candidates.push_back({best,second,label,target});
 }
 std::sort(candidates.begin(),candidates.end(),[](auto a,auto b){return a.score>b.score;});
 for(auto m:candidates){
  if(m.target>=0&&m.score>=.65&&m.score-m.runner>=.12&&!used.count(m.target)){
   auto&g=global[m.target];auto&v=embeds.at(m.local);
   // Bounded running center. No unconfident sample contaminates a profile.
   int weight=std::min(g.n,8);for(size_t i=0;i<v.size();++i)g.center[i]=(weight*g.center[i]+v[i])/(weight+1);unit(g.center);g.n++;used.insert(m.target);result[m.local]=m.target+1;
  }else if(m.score<.40&&global.size()<max_speakers){
   global.push_back({embeds.at(m.local),1});result[m.local]=int(global.size());
  }else result[m.local]=0;
 }
 return result;
}
}
int main(int argc,char**argv){
 try {
  check(argc==5||argc==6,"usage: diarize SEG EMB WAV BLOCK_SECONDS [WAV2]");
  // Optional block size solely for cross-window qualification. Production calls 120.
  int block=std::stoi(argv[4]);check(block>=12&&block<=120,"invalid block size");
  Wave left(argv[3]);std::unique_ptr<Wave>right;
  if(argc==6){right=std::make_unique<Wave>(argv[5]);check(right->frames==left.frames,"channel size mismatch");}
  SherpaOnnxOfflineSpeakerDiarizationConfig cfg{};
  cfg.segmentation.pyannote.model=argv[1];cfg.segmentation.num_threads=2;cfg.segmentation.provider="cpu";
  cfg.embedding.model=argv[2];cfg.embedding.num_threads=2;cfg.embedding.provider="cpu";
  cfg.clustering.num_clusters=-1;cfg.clustering.threshold=1.0f;cfg.min_duration_on=.2f;cfg.min_duration_off=.2f;
  std::unique_ptr<const SherpaOnnxOfflineSpeakerDiarization,decltype(&SherpaOnnxDestroyOfflineSpeakerDiarization)> diar(SherpaOnnxCreateOfflineSpeakerDiarization(&cfg),SherpaOnnxDestroyOfflineSpeakerDiarization);
  check(diar&&SherpaOnnxOfflineSpeakerDiarizationGetSampleRate(diar.get())==rate,"diarization init");
  std::unique_ptr<Embed,decltype(&SherpaOnnxDestroySpeakerEmbeddingExtractor)> emb(SherpaOnnxCreateSpeakerEmbeddingExtractor(&cfg.embedding),SherpaOnnxDestroySpeakerEmbeddingExtractor);
  check(bool(emb),"embedding init");
  std::vector<Cluster> global;size_t output=0;
  std::cout<<std::fixed<<std::setprecision(4);
  for(size_t core=0;core<left.frames;core+=size_t(block)*rate){
   size_t end_core=std::min(left.frames,core+size_t(block)*rate);
   size_t start=core>context*rate?core-context*rate:0,end=std::min(left.frames,end_core+context*rate);
   Vec audio=left.read(start,end-start);
   if(right){Vec b=right->read(start,end-start);for(size_t i=0;i<audio.size();i++)audio[i]=(audio[i]+b[i])*.5f;}
   check(!audio.empty(),"empty block");
   // Digital silence contains no speaker; also avoids wasting model work
   // across long intentionally silent recordings.
   if(std::all_of(audio.begin(),audio.end(),[](float x){return x==0;}))continue;
   std::unique_ptr<const SherpaOnnxOfflineSpeakerDiarizationResult,decltype(&SherpaOnnxOfflineSpeakerDiarizationDestroyResult)> result(SherpaOnnxOfflineSpeakerDiarizationProcess(diar.get(),audio.data(),int32_t(audio.size())),SherpaOnnxOfflineSpeakerDiarizationDestroyResult);
   check(bool(result),"diarization failed");
   int n=SherpaOnnxOfflineSpeakerDiarizationResultGetNumSegments(result.get());check(n>=0&&n<=4000,"segment count");
   if(!n)continue;
   std::unique_ptr<const SherpaOnnxOfflineSpeakerDiarizationSegment,decltype(&SherpaOnnxOfflineSpeakerDiarizationDestroySegment)> raw(SherpaOnnxOfflineSpeakerDiarizationResultSortByStartTime(result.get()),SherpaOnnxOfflineSpeakerDiarizationDestroySegment);
   check(bool(raw),"segment list");
   std::vector<Segment> segments;std::set<int>labels;double duration=double(audio.size())/rate;
   for(int i=0;i<n;++i){auto&s=raw.get()[i];check(std::isfinite(s.start)&&std::isfinite(s.end)&&s.start>=0&&s.end>=s.start&&s.end<=duration+.5&&s.speaker>=0&&s.speaker<max_speakers,"speaker segment bounds");double a=std::min<double>(s.start,duration),b=std::min<double>(s.end,duration);if(b>a){segments.push_back({a,b,s.speaker});labels.insert(s.speaker);}}
   std::map<int,Vec> vectors;for(int label:labels)vectors[label]=embedding(emb.get(),clean_audio(audio,segments,label));
   auto mapping=link(vectors,global);
   for(auto s:segments){double a=std::max(double(core)/rate,s.start+double(start)/rate),b=std::min(double(end_core)/rate,s.end+double(start)/rate);if(b>a){check(++output<=100000,"output segment limit");std::cout<<a<<" "<<b<<" "<<mapping.at(s.speaker)<<"\n";}}
  }
  return 0;
 }catch(const std::exception&e){std::cerr<<"diarization failed: "<<e.what()<<"\n";return 1;}
}
