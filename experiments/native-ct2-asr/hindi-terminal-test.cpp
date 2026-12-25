#include "hindi-terminal.hpp"

#include <cassert>
#include <iostream>
#include <limits>

int main() {
  using rc::take_hindi_terminal_timestamp;
  using ids_t = std::vector<std::size_t>;
  int checks = 0;
  auto accepts = [&](ids_t ids, const ids_t& text, double duration,
                     std::optional<double> terminal) {
    auto actual = take_hindi_terminal_timestamp(ids, duration);
    assert(actual == terminal && ids == text);
    ++checks;
  };
  auto rejects = [&](ids_t ids, double duration) {
    auto original = ids;
    bool rejected = false;
    try { (void)take_hindi_terminal_timestamp(ids, duration); }
    catch (const std::invalid_argument&) { rejected = true; }
    assert(rejected && ids == original);
    ++checks;
  };

  accepts({1, 42}, {1, 42}, 9.12, std::nullopt);
  accepts({1, 42, 50820}, {1, 42}, 9.12, 9.12);
  accepts({1, 42, 50820}, {1, 42}, 9.10, 9.12);
  accepts({1, 42, 50414}, {1, 42}, 9.12, 1.0);
  accepts({1, 50414, 50414, 42, 50820}, {1, 42}, 9.12, 9.12);
  accepts({1, 50414, 50414, 42, 50464, 50464, 3, 50820},
          {1, 42, 3}, 9.12, 9.12);
  rejects({50820}, 9.12);
  rejects({50820, 1}, 9.12);
  rejects({1, 50820, 2}, 9.12);
  rejects({1, 50820, 50820}, 9.12);
  rejects({1, 50414, 50415, 2, 50820}, 9.12);
  rejects({1, 50414, 50414, 50414, 2, 50820}, 9.12);
  rejects({1, 50414, 50414, 2, 50414}, 9.12);
  rejects({1, 50414, 50414, 2, 50413}, 9.12);
  rejects({1, 50414, 50414, 2}, 9.12);
  rejects({1, 50257}, 9.12);
  rejects({1, 50258}, 9.12);
  rejects({1, 50363}, 9.12);
  rejects({1, 50364}, 9.12);
  rejects({1, 51865}, 9.12);
  accepts({1, 50820}, {1}, 9.05, 9.12);   // terminal overshoot seen on real speech
  accepts({1, 50820}, {1}, 8.62, 9.12);   // up to the 0.5 s bound
  rejects({1, 50820}, 8.6);               // beyond it
  rejects({1, 50820, 50820, 2, 50830}, 9.05);  // interior markers keep 0.04 s
  rejects({1}, 0);
  rejects({1}, std::numeric_limits<double>::quiet_NaN());
  rejects({}, 9.12);
  std::cout << "Hindi timestamp grammar: " << checks << " checks passed\n";
}
