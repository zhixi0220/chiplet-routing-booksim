#ifndef _CHIPLET_35D_HPP_
#define _CHIPLET_35D_HPP_

#include "network.hpp"
#include "routefunc.hpp"

class Chiplet35D : public Network {
private:
  int _num_iods;
  int _iod_vl_remove_pct;
  int _chiplet_vl_remove_pct;
  int _interposer_latency;
  string _vl_selection;

  void _ComputeSize(const Configuration &config);
  void _BuildNet(const Configuration &config);

public:
  Chiplet35D(const Configuration &config, const string &name);
  ~Chiplet35D();

  static void RegisterRoutingFunctions();
};

void depth_first_chiplet_35d(const Router *r, const Flit *f,
                             int in_channel, OutputSet *outputs,
                             bool inject);

#endif
