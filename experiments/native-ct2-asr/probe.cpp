#include <cmath>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>
#include "ctranslate2/models/whisper.h"
int main(int argc, char** argv) {
  try {
    if (argc != 6) throw std::runtime_error("model feature-file sot no-ts frames required");
    std::vector<float> data(80*3000);
    std::ifstream input(argv[2], std::ios::binary);
    if (!input.read(reinterpret_cast<char*>(data.data()), data.size()*sizeof(float)) ||
        input.peek()!=std::char_traits<char>::eof()) throw std::runtime_error("invalid feature tensor");
    for (auto v : data) if (!std::isfinite(v)) throw std::runtime_error("nonfinite feature");
    using namespace ctranslate2;
    ReplicaPoolConfig config;
    config.num_threads_per_replica=4;
    models::Whisper engine(argv[1], Device::CPU, ComputeType::INT8, {0}, false, config);
    if (engine.is_multilingual() || engine.n_mels()!=80) throw std::runtime_error("unexpected model");
    StorageView feature({1,80,3000}, data);
    auto encoded=engine.encode(feature,false).get();
    models::WhisperOptions options;
    options.beam_size=5;
    options.return_no_speech_prob=true;
    size_t sot=std::stoul(argv[3]), no_ts=std::stoul(argv[4]);
    auto results=engine.generate(encoded,std::vector<std::vector<size_t>>{{sot,no_ts}},options);
    auto result=results[0].get();
    if (result.sequences_ids.size()!=1 || result.sequences_ids[0].empty())
      throw std::runtime_error("empty output");
    auto tokens=result.sequences_ids[0];
    for (auto t:tokens) std::cout<<t<<" ";
    std::cout<<"\n";
    size_t frames=std::stoul(argv[5]);
    if (frames==0 || frames>3000) throw std::runtime_error("invalid frames");
    auto aligned=engine.align(encoded,{sot},{tokens},{frames},7)[0].get();
    for (auto pair:aligned.alignments) std::cout<<pair.first<<":"<<pair.second<<" ";
    std::cout<<"\n";
  } catch (const std::exception& e) { std::cerr<<e.what()<<"\n"; return 1; }
}
