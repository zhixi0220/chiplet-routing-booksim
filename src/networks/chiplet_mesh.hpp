#ifndef _CHIPLET_MESH_HPP_
#define _CHIPLET_MESH_HPP_

#include "network.hpp"
#include "routefunc.hpp"

class ChipletMesh : public Network {
private:
  int _chiplets;
  int _chiplet_k;
  int _boundary_routers;
  int _interposer_k;
  int _interposer_latency;
  string _boundary_placement;

  int _nodes_per_chiplet;
  int _routers_per_chiplet;
  int _interposer_routers;

  void _ComputeSize(const Configuration &config);
  void _BuildNet(const Configuration &config);

public:
  ChipletMesh(const Configuration &config, const string &name);
  ~ChipletMesh();

  static void RegisterRoutingFunctions();

  static int ChipletOfNode(int node);
  static int LocalNodeOf(int node);
  static int ChipletRouter(int chiplet, int local_router);
  static int InterposerRouter(int index);
};

void naive_xy_chiplet_mesh(const Router *r, const Flit *f,
                           int in_channel, OutputSet *outputs,
                           bool inject);

void mtr_chiplet_mesh(const Router *r, const Flit *f,
                      int in_channel, OutputSet *outputs,
                      bool inject);

void presort_mtr_chiplet_mesh(const Router *r, const Flit *f,
                              int in_channel, OutputSet *outputs,
                              bool inject);

void depth_first_chiplet_mesh(const Router *r, const Flit *f,
                              int in_channel, OutputSet *outputs,
                              bool inject);

void updown_chiplet_mesh(const Router *r, const Flit *f,
                         int in_channel, OutputSet *outputs,
                         bool inject);

void global_2vc_chiplet_mesh(const Router *r, const Flit *f,
                             int in_channel, OutputSet *outputs,
                             bool inject);

void deft_chiplet_mesh(const Router *r, const Flit *f,
                       int in_channel, OutputSet *outputs,
                       bool inject);

void vda_chiplet_mesh(const Router *r, const Flit *f,
                      int in_channel, OutputSet *outputs,
                      bool inject);

extern int gChipletNum;
extern int gChipletK;
extern int gBoundaryRouters;
extern int gInterposerK;
extern int gChipletNodesPerChiplet;
extern int gChipletRoutersPerChiplet;
extern int gInterposerRouters;
extern int gBoundaryPlacementMode;

#endif
