#ifndef _RECOVERY_ROUTING_HPP_
#define _RECOVERY_ROUTING_HPP_

#include <vector>
#include "config_utils.hpp"
#include "router.hpp"
#include "flit.hpp"
#include "outputset.hpp"

class Network;

// Faulty-mesh tables (populated when link_faults > 0 on 2D mesh)
extern bool gMeshHasFaults;
extern int gMeshFaultK;
extern vector<vector<vector<int> > > gMeshShortestPorts; // [r][dst] -> list of minimal out ports
extern vector<vector<int> > gMeshUpDownPort;             // [r][dst] -> Up*/Down* out port

void BuildFaultyMeshTables(Network *net, int k, int num_faults, int seed);
void RegisterRecoveryRoutingFunctions(const Configuration &config);

#endif
