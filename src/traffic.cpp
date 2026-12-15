// $Id$

/*
 Copyright (c) 2007-2015, Trustees of The Leland Stanford Junior University
 All rights reserved.

 Redistribution and use in source and binary forms, with or without
 modification, are permitted provided that the following conditions are met:

 Redistributions of source code must retain the above copyright notice, this 
 list of conditions and the following disclaimer.
 Redistributions in binary form must reproduce the above copyright notice, this
 list of conditions and the following disclaimer in the documentation and/or
 other materials provided with the distribution.

 THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND
 ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
 WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE 
 DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR
 ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
 (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
 LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON
 ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
 (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
 SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
*/

#include <iostream>
#include <sstream>
#include <ctime>
#include "random_utils.hpp"
#include "traffic.hpp"

TrafficPattern::TrafficPattern(int nodes)
: _nodes(nodes)
{
  if(nodes <= 0) {
    cout << "Error: Traffic patterns require at least one node." << endl;
    exit(-1);
  }
}

void TrafficPattern::reset()
{

}

TrafficPattern * TrafficPattern::New(string const & pattern, int nodes, 
				     Configuration const * const config)
{
  string pattern_name;
  string param_str;
  size_t left = pattern.find_first_of('(');
  if(left == string::npos) {
    pattern_name = pattern;
  } else {
    pattern_name = pattern.substr(0, left);
    size_t right = pattern.find_last_of(')');
    if(right == string::npos) {
      param_str = pattern.substr(left+1);
    } else {
      param_str = pattern.substr(left+1, right-left-1);
    }
  }
  vector<string> params = tokenize_str(param_str);
  
  TrafficPattern * result = NULL;
  if(pattern_name == "bitcomp") {
    result = new BitCompTrafficPattern(nodes);
  } else if(pattern_name == "transpose") {
    result = new TransposeTrafficPattern(nodes);
  } else if(pattern_name == "bitrev") {
    result = new BitRevTrafficPattern(nodes);
  } else if(pattern_name == "shuffle") {
    result = new ShuffleTrafficPattern(nodes);
  } else if(pattern_name == "randperm") {
    int perm_seed = -1;
    if(params.empty()) {
      if(config) {
	if(config->GetStr("perm_seed") == "time") {
	  perm_seed = int(time(NULL));
	  cout << "SEED: perm_seed=" << perm_seed << endl;
	} else {
	  perm_seed = config->GetInt("perm_seed");
	}
      } else {
	cout << "Error: Missing parameter for random permutation traffic pattern: " << pattern << endl;
	exit(-1);
      }
    } else {
      perm_seed = atoi(params[0].c_str());
    }
    result = new RandomPermutationTrafficPattern(nodes, perm_seed);
  } else if(pattern_name == "uniform") {
    result = new UniformRandomTrafficPattern(nodes);
  } else if(pattern_name == "background") {
    vector<int> excludes = tokenize_int(params[0]);
    result = new UniformBackgroundTrafficPattern(nodes, excludes);
  } else if(pattern_name == "diagonal") {
    result = new DiagonalTrafficPattern(nodes);
  } else if(pattern_name == "asymmetric") {
    result = new AsymmetricTrafficPattern(nodes);
  } else if(pattern_name == "taper64") {
    result = new Taper64TrafficPattern(nodes);
  } else if(pattern_name == "bad_dragon") {
    bool missing_params = false;
    int k = -1;
    if(params.size() < 1) {
      if(config) {
	k = config->GetInt("k");
      } else {
	missing_params = true;
      }
    } else {
      k = atoi(params[0].c_str());
    }
    int n = -1;
    if(params.size() < 2) {
      if(config) {
	n = config->GetInt("n");
      } else {
	missing_params = true;
      }
    } else {
      n = atoi(params[1].c_str());
    }
    if(missing_params) {
      cout << "Error: Missing parameters for dragonfly bad permutation traffic pattern: " << pattern << endl;
      exit(-1);
    }
    result = new BadPermDFlyTrafficPattern(nodes, k, n);
  } else if((pattern_name == "tornado") || (pattern_name == "neighbor") ||
	    (pattern_name == "badperm_yarc")) {
    bool missing_params = false;
    int k = -1;
    if(params.size() < 1) {
      if(config) {
	k = config->GetInt("k");
      } else {
	missing_params = true;
      }
    } else {
      k = atoi(params[0].c_str());
    }
    int n = -1;
    if(params.size() < 2) {
      if(config) {
	n = config->GetInt("n");
      } else {
	missing_params = true;
      }
    } else {
      n = atoi(params[1].c_str());
    }
    int xr = -1;
    if(params.size() < 3) {
      if(config) {
	xr = config->GetInt("xr");
      } else {
	missing_params = true;
      }
    } else {
      xr = atoi(params[2].c_str());
    }
    if(missing_params) {
      cout << "Error: Missing parameters for digit permutation traffic pattern: " << pattern << endl;
      exit(-1);
    }
    if(pattern_name == "tornado") {
      result = new TornadoTrafficPattern(nodes, k, n, xr);
    } else if(pattern_name == "neighbor") {
      result = new NeighborTrafficPattern(nodes, k, n, xr);
    } else if(pattern_name == "badperm_yarc") {
      result = new BadPermYarcTrafficPattern(nodes, k, n, xr);
    }
  } else if(pattern_name == "hotspot") {
    if(params.empty()) {
      params.push_back("-1");
    } 
    vector<int> hotspots = tokenize_int(params[0]);
    for(size_t i = 0; i < hotspots.size(); ++i) {
      if(hotspots[i] < 0) {
	hotspots[i] = RandomInt(nodes - 1);
      }
    }
    vector<int> rates;
    if(params.size() >= 2) {
      rates = tokenize_int(params[1]);
      rates.resize(hotspots.size(), rates.back());
    } else {
      rates.resize(hotspots.size(), 1);
    }
    result = new HotSpotTrafficPattern(nodes, hotspots, rates);
  } else if(pattern_name == "bitrot") {
    result = new BitRotTrafficPattern(nodes);
  } else if(pattern_name == "bitcomp_mod") {
    result = new BitCompModTrafficPattern(nodes);
  } else if(pattern_name == "shuffle_mod") {
    result = new ShuffleModTrafficPattern(nodes);
  } else if(pattern_name == "transpose_mod") {
    result = new TransposeModTrafficPattern(nodes);
  } else if(pattern_name == "tornado_mod") {
    int k = params.empty() ? 8 : atoi(params[0].c_str());
    result = new TornadoModTrafficPattern(nodes, k);
  } else if(pattern_name == "badperm_yarc_mod") {
    int k = params.empty() ? 8 : atoi(params[0].c_str());
    result = new BadPermYarcModTrafficPattern(nodes, k);
  } else if(pattern_name == "apu_asac") {
    int gpu_nodes = params.empty() ? (nodes - 4) : atoi(params[0].c_str());
    result = new ApuAsacTrafficPattern(nodes, gpu_nodes);
  } else if(pattern_name == "chiplet_local") {
    int npc = params.size() >= 1 ? atoi(params[0].c_str()) : 16;
    int local_pct = params.size() >= 2 ? atoi(params[1].c_str()) : 30;
    result = new ChipletLocalTrafficPattern(nodes, npc, local_pct);
  } else {
    cout << "Error: Unknown traffic pattern: " << pattern << endl;
    exit(-1);
  }
  return result;
}

PermutationTrafficPattern::PermutationTrafficPattern(int nodes)
  : TrafficPattern(nodes)
{
  
}

BitPermutationTrafficPattern::BitPermutationTrafficPattern(int nodes)
  : PermutationTrafficPattern(nodes)
{
  if((nodes & -nodes) != nodes) {
    cout << "Error: Bit permutation traffic patterns require the number of "
	 << "nodes to be a power of two." << endl;
    exit(-1);
  }
}

BitCompTrafficPattern::BitCompTrafficPattern(int nodes)
  : BitPermutationTrafficPattern(nodes)
{
  
}

int BitCompTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  int const mask = _nodes - 1;
  return ~source & mask;
}

TransposeTrafficPattern::TransposeTrafficPattern(int nodes)
  : BitPermutationTrafficPattern(nodes), _shift(0)
{
  while(nodes >>= 1) {
    ++_shift;
  }
  if(_shift % 2) {
    cout << "Error: Transpose traffic pattern requires the number of nodes to "
	 << "be an even power of two." << endl;
    exit(-1);
  }
  _shift >>= 1;
}

int TransposeTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  int const mask_lo = (1 << _shift) - 1;
  int const mask_hi = mask_lo << _shift;
  return (((source >> _shift) & mask_lo) | ((source << _shift) & mask_hi));
}

BitRevTrafficPattern::BitRevTrafficPattern(int nodes)
  : BitPermutationTrafficPattern(nodes)
{
  
}

int BitRevTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  int result = 0;
  for(int n = _nodes; n > 1; n >>= 1) {
    result = (result << 1) | (source % 2);
    source >>= 1;
  }
  return result;
}

ShuffleTrafficPattern::ShuffleTrafficPattern(int nodes)
  : BitPermutationTrafficPattern(nodes)
{

}

int ShuffleTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  int const shifted = source << 1;
  return ((shifted & (_nodes - 1)) | bool(shifted & _nodes));
}

DigitPermutationTrafficPattern::DigitPermutationTrafficPattern(int nodes, int k,
							       int n, int xr)
  : PermutationTrafficPattern(nodes), _k(k), _n(n), _xr(xr)
{
  
}

TornadoTrafficPattern::TornadoTrafficPattern(int nodes, int k, int n, int xr)
  : DigitPermutationTrafficPattern(nodes, k, n, xr)
{

}

int TornadoTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));

  int offset = 1;
  int result = 0;

  for(int n = 0; n < _n; ++n) {
    result += offset *
      (((source / offset) % (_xr * _k) + ((_xr * _k + 1) / 2 - 1)) % (_xr * _k));
    offset *= (_xr * _k);
  }
  return result;
}

NeighborTrafficPattern::NeighborTrafficPattern(int nodes, int k, int n, int xr)
  : DigitPermutationTrafficPattern(nodes, k, n, xr)
{

}

int NeighborTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));

  int offset = 1;
  int result = 0;
  
  for(int n = 0; n < _n; ++n) {
    result += offset *
      (((source / offset) % (_xr * _k) + 1) % (_xr * _k));
    offset *= (_xr * _k);
  }
  return result;
}

RandomPermutationTrafficPattern::RandomPermutationTrafficPattern(int nodes, 
								 int seed)
  : TrafficPattern(nodes)
{
  _dest.resize(nodes);
  randomize(seed);
}

void RandomPermutationTrafficPattern::randomize(int seed)
{
  vector<long> save_x;
  vector<double> save_u;
  SaveRandomState(save_x, save_u);
  RandomSeed(seed);

  _dest.assign(_nodes, -1);

  for(int i = 0; i < _nodes; ++i) {
    int ind = RandomInt(_nodes - 1 - i);

    int j = 0;
    int cnt = 0;
    while((cnt < ind) || (_dest[j] != -1)) {
      if(_dest[j] == -1) {
	++cnt;
      }
      ++j;
      assert(j < _nodes);
    }

    _dest[j] = i;
  }

  RestoreRandomState(save_x, save_u); 
}

int RandomPermutationTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  assert((_dest[source] >= 0) && (_dest[source] < _nodes));
  return _dest[source];
}

RandomTrafficPattern::RandomTrafficPattern(int nodes)
  : TrafficPattern(nodes)
{

}

UniformRandomTrafficPattern::UniformRandomTrafficPattern(int nodes)
  : RandomTrafficPattern(nodes)
{

}

int UniformRandomTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  return RandomInt(_nodes - 1);
}

UniformBackgroundTrafficPattern::UniformBackgroundTrafficPattern(int nodes, vector<int> excluded_nodes)
  : RandomTrafficPattern(nodes)
{
  for(size_t i = 0; i < excluded_nodes.size(); ++i) {
    int const node = excluded_nodes[i];
    assert((node >= 0) && (node < _nodes));
    _excluded.insert(node);
  }
}

int UniformBackgroundTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));

  int result;

  do {
    result = RandomInt(_nodes - 1);
  } while(_excluded.count(result) > 0);

  return result;
}

DiagonalTrafficPattern::DiagonalTrafficPattern(int nodes)
  : RandomTrafficPattern(nodes)
{

}

int DiagonalTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  return ((RandomInt(2) == 0) ? ((source + 1) % _nodes) : source);
}

AsymmetricTrafficPattern::AsymmetricTrafficPattern(int nodes)
  : RandomTrafficPattern(nodes)
{

}

int AsymmetricTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  int const half = _nodes / 2;
  return (source % half) + (RandomInt(1) ? half : 0);
}

Taper64TrafficPattern::Taper64TrafficPattern(int nodes)
  : RandomTrafficPattern(nodes)
{
  if(nodes != 64) {
    cout << "Error: Tthe Taper64 traffic pattern requires the number of nodes "
	 << "to be exactly 64." << endl;
    exit(-1);
  }
}

int Taper64TrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  if(RandomInt(1)) {
    return ((64 + source + 8 * (RandomInt(2) - 1) + (RandomInt(2) - 1)) % 64);
  } else {
    return RandomInt(_nodes - 1);
  }
}

BadPermDFlyTrafficPattern::BadPermDFlyTrafficPattern(int nodes, int k, int n)
  : DigitPermutationTrafficPattern(nodes, k, n, 1)
{
  
}

int BadPermDFlyTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));

  int const grp_size_routers = 2 * _k;
  int const grp_size_nodes = grp_size_routers * _k;

  return ((RandomInt(grp_size_nodes - 1) + ((source / grp_size_nodes) + 1) * grp_size_nodes) % _nodes);
}

BadPermYarcTrafficPattern::BadPermYarcTrafficPattern(int nodes, int k, int n, 
						     int xr)
  : DigitPermutationTrafficPattern(nodes, k, n, xr)
{

}

int BadPermYarcTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  int const row = source / (_xr * _k);
  return RandomInt((_xr * _k) - 1) * (_xr * _k) + row;
}

HotSpotTrafficPattern::HotSpotTrafficPattern(int nodes, vector<int> hotspots, 
					     vector<int> rates)
  : TrafficPattern(nodes), _hotspots(hotspots), _rates(rates), _max_val(-1)
{
  assert(!_hotspots.empty());
  size_t const size = _hotspots.size();
  _rates.resize(size, _rates.empty() ? 1 : _rates.back());
  for(size_t i = 0; i < size; ++i) {
    int const hotspot = _hotspots[i];
    assert((hotspot >= 0) && (hotspot < _nodes));
    int const rate = _rates[i];
    assert(rate > 0);
    _max_val += rate;
  }
}

int HotSpotTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));

  if(_hotspots.size() == 1) {
    return _hotspots[0];
  }

  int pct = RandomInt(_max_val);

  for(size_t i = 0; i < (_hotspots.size() - 1); ++i) {
    int const limit = _rates[i];
    if(limit > pct) {
      return _hotspots[i];
    } else {
      pct -= limit;
    }
  }
  assert(_rates.back() > pct);
  return _hotspots.back();
}

BitRotTrafficPattern::BitRotTrafficPattern(int nodes)
  : TrafficPattern(nodes), _p2(1), _bits(0)
{
  while((_p2 << 1) <= nodes) {
    _p2 <<= 1;
    ++_bits;
  }
}

int BitRotTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  if(source < _p2 && _bits > 0) {
    return ((source >> 1) | ((source & 1) << (_bits - 1)));
  }
  return (source + _p2 / 2) % _nodes;
}

BitCompModTrafficPattern::BitCompModTrafficPattern(int nodes)
  : TrafficPattern(nodes)
{
}

int BitCompModTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  return _nodes - 1 - source;
}

ShuffleModTrafficPattern::ShuffleModTrafficPattern(int nodes)
  : TrafficPattern(nodes), _p2(1)
{
  while((_p2 << 1) <= nodes) {
    _p2 <<= 1;
  }
}

int ShuffleModTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  if(source < _p2) {
    int const shifted = source << 1;
    return (shifted & (_p2 - 1)) | int((shifted & _p2) != 0);
  }
  return ((source * 2) + 1) % _nodes;
}

TransposeModTrafficPattern::TransposeModTrafficPattern(int nodes)
  : TrafficPattern(nodes), _p2(1), _shift(0)
{
  int b = 0;
  while((_p2 << 1) <= nodes) {
    _p2 <<= 1;
    ++b;
  }
  if(b % 2 == 1 && _p2 > 1) {
    _p2 >>= 1;
    --b;
  }
  _shift = b >> 1;
}

int TransposeModTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  if(source < _p2 && _shift > 0) {
    int const mask_lo = (1 << _shift) - 1;
    int const mask_hi = mask_lo << _shift;
    return (((source >> _shift) & mask_lo) | ((source << _shift) & mask_hi));
  }
  return (_nodes - 1 - source);
}

TornadoModTrafficPattern::TornadoModTrafficPattern(int nodes, int k)
  : TrafficPattern(nodes), _k(k > 1 ? k : 8)
{
}

int TornadoModTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  int const x = source % _k;
  int const y = source / _k;
  int const nx = (x + (_k + 1) / 2 - 1) % _k;
  int const ny_max = (_nodes + _k - 1) / _k;
  int const ny = (y + (ny_max + 1) / 2 - 1) % ny_max;
  int d = ny * _k + nx;
  return d % _nodes;
}

BadPermYarcModTrafficPattern::BadPermYarcModTrafficPattern(int nodes, int k)
  : TrafficPattern(nodes), _k(k > 1 ? k : 8)
{
}

int BadPermYarcModTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  int const row = source / _k;
  int const cols = (_nodes + _k - 1) / _k;
  int d = RandomInt(cols - 1) * _k + (row % _k);
  return d % _nodes;
}

ApuAsacTrafficPattern::ApuAsacTrafficPattern(int nodes, int gpu_nodes)
  : TrafficPattern(nodes), _gpu_nodes(gpu_nodes)
{
}

int ApuAsacTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  int const cpu_nodes = _nodes - _gpu_nodes;
  if(source >= _gpu_nodes && cpu_nodes > 0) {
    // CPU offloading jobs to GPUs and accessing shared memory across chiplets
    return RandomInt(_gpu_nodes - 1);
  }
  // GPU nodes: 35% to CPU/shared memory, 45% to other GPUs, 20% intra-GPU
  int r = RandomInt(99);
  if(r < 35 && cpu_nodes > 0) {
    return _gpu_nodes + RandomInt(cpu_nodes - 1);
  } else if(r < 80) {
    int chip_sz = _gpu_nodes / 4;
    if(chip_sz <= 0) chip_sz = 1;
    int my_c = source / chip_sz;
    int dst_c = (my_c + 1 + RandomInt(2)) % 4;
    return (dst_c * chip_sz + RandomInt(chip_sz - 1)) % _gpu_nodes;
  } else {
    int chip_sz = _gpu_nodes / 4;
    if(chip_sz <= 0) chip_sz = 1;
    int my_c = source / chip_sz;
    int d = my_c * chip_sz + RandomInt(chip_sz - 1);
    if(d == source) d = my_c * chip_sz + ((source + 1) % chip_sz);
    return d % _gpu_nodes;
  }
}

ChipletLocalTrafficPattern::ChipletLocalTrafficPattern(int nodes, int npc, int local_pct)
  : TrafficPattern(nodes), _npc(npc > 0 ? npc : 16), _local_pct(local_pct)
{
}

int ChipletLocalTrafficPattern::dest(int source)
{
  assert((source >= 0) && (source < _nodes));
  int num_chips = (_nodes + _npc - 1) / _npc;
  int my_chip = source / _npc;
  if(num_chips <= 1 || RandomInt(99) < _local_pct) {
    int base = my_chip * _npc;
    int sz = min(_npc, _nodes - base);
    if(sz <= 1) return source;
    int d = base + RandomInt(sz - 1);
    if(d == source) d = base + ((source - base + 1) % sz);
    return d;
  }
  int dst_chip = (my_chip + 1 + RandomInt(num_chips - 2)) % num_chips;
  int base = dst_chip * _npc;
  int sz = min(_npc, _nodes - base);
  return base + RandomInt(sz - 1);
}
