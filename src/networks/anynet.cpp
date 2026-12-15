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

/*anynet
 *
 *Network setup file format
 *example 1:
 *router 0 router 1 15 router 2
 *
 *Router 0 is connect to router 1 with a 15-cycle channel, and router 0 is connected to
 * router 2 with a 1-cycle channel, the channels latency are unidirectional, so channel 
 * from router 1 back to router 0 is only single-cycle because it was not specified
 *
 *example 2:
 *router 0 node 0 node 1 5 node 2 5
 *
 *Router 0 is directly connected to node 0-2. Channel latency is 5cycles for 1 and 2. In 
 * this case the latency specification is bidirectional, the injeciton and ejection lat
 * for node 1 and 2 are 5-cycle
 *
 *other notes:
 *
 *Router and node numbers must be sequential starting with 0
 *Credit channel latency follows the channel latency, even though it travels in revse
 * direction this might not be desired
 *
 */

#include "anynet.hpp"
#include <fstream>
#include <sstream>
#include <limits>
#include <algorithm>
#include <unordered_map>
#include <cstdint>
//this is a hack, I can't easily get the routing talbe out of the network
map<int, int>* global_routing_table;

namespace {

struct _TableCand {
  int out_port;
  int vc_begin;
  int vc_end;
};

int gTableSFMode = 1;
vector<vector<int> > gAnyNetInPortToPrevRouter;
vector<map<int, int> > gAnyNetNodeToOutPort;
map<int, int> gAnyNetNodeToRouter;

// Packed key: (cur_router[16], dst_node[16], prev_router_bias[16], in_vc_bias[16])
inline uint64_t _PackRouteKey(int cur_r, int dst_n, int prev_r, int in_vc) {
  uint64_t a = static_cast<uint64_t>(cur_r & 0xFFFF);
  uint64_t b = static_cast<uint64_t>(dst_n & 0xFFFF);
  uint64_t c = static_cast<uint64_t>((prev_r + 16) & 0xFFFF);
  uint64_t d = static_cast<uint64_t>((in_vc + 16) & 0xFFFF);
  return (a << 48) | (b << 32) | (c << 16) | d;
}

inline uint64_t _PackInjectKey(int src_n, int dst_n) {
  return (static_cast<uint64_t>(src_n & 0xFFFFFFFF) << 32) |
         static_cast<uint64_t>(dst_n & 0xFFFFFFFF);
}

unordered_map<uint64_t, vector<_TableCand> > gExtRoutingTable;
unordered_map<uint64_t, pair<int, int> > gExtInjectVCs;
bool gHasExtRoutingTable = false;

} // namespace

AnyNet::AnyNet( const Configuration &config, const string & name )
  :  Network( config, name ), _quiet(false){

  _quiet = (config.GetInt("anynet_quiet") > 0);
  gTableSFMode = config.GetInt("table_sf_mode");
  router_list.resize(2);
  _ComputeSize( config );
  _Alloc( );
  _BuildNet( config );
}

AnyNet::~AnyNet(){
  if(gPrintActivity) {
    for(int c = 0; c < _channels; ++c) {
      FlitChannel const * ch = _chan[c];
      if(!ch || !ch->GetSource() || !ch->GetSink()) continue;
      int sr = ch->GetSource()->GetID();
      int dr = ch->GetSink()->GetID();
      const vector<int> &act = ch->GetActivity();
      long long busy = 0;
      for(size_t i = 0; i < act.size(); ++i) busy += act[i];
      long long tot = GetSimTime();
      double util = (tot > 0) ? ((double)busy / (double)tot) : 0.0;
      cout << "LINK_ACT " << sr << " " << dr << " " << busy << " " << tot << " " << util << "\n";
    }
  }
  for(int i = 0; i < 2; ++i) {
    for(map<int, map<int, pair<int,int> > >::iterator iter = router_list[i].begin();
	iter != router_list[i].end();
	++iter) {
      iter->second.clear();
    }
  }
}

void AnyNet::_ComputeSize( const Configuration &config ){
  file_name = config.GetStr("network_file");
  if(file_name==""){
    cout<<"No network file name provided"<<endl;
    exit(-1);
  }
  //parse the network description file
  readFile();

  _channels =0;
  if(!_quiet) {
    cout<<"========================Network File Parsed=================\n";
    cout<<"******************node listing**********************\n";
    map<int,  int >::iterator iter;
    for(iter = node_list.begin(); iter!=node_list.end(); iter++){
      cout<<"Node "<<iter->first;
      cout<<"\tRouter "<<iter->second<<endl;
    }

    map<int,   map<int, pair<int,int> > >::iterator iter3;
    cout<<"\n****************router to node listing*************\n";
    for(iter3 = router_list[0].begin(); iter3!=router_list[0].end(); iter3++){
      cout<<"Router "<<iter3->first<<endl;
      map<int, pair<int,int> >::iterator iter2;
      for(iter2 = iter3->second.begin(); 
	  iter2!=iter3->second.end(); 
	  iter2++){
	cout<<"\t Node "<<iter2->first<<" lat "<<iter2->second.second<<endl;
      }
    }

    cout<<"\n*****************router to router listing************\n";
  }
  map<int,   map<int, pair<int,int> > >::iterator iter3;
  for(iter3 = router_list[1].begin(); iter3!=router_list[1].end(); iter3++){
    if(!_quiet) cout<<"Router "<<iter3->first<<endl;
    map<int, pair<int,int> >::iterator iter2;
    if(iter3->second.size() == 0){
      cout<<"Caution Router "<<iter3->first
	  <<" is not connected to any other Router\n"<<endl;
    }
    for(iter2 = iter3->second.begin(); 
	iter2!=iter3->second.end(); 
	iter2++){
      if(!_quiet) cout<<"\t Router "<<iter2->first<<" lat "<<iter2->second.second<<endl;
      _channels++;
    }
  }

  _size = router_list[1].size();
  _nodes = node_list.size();

}



void AnyNet::_BuildNet( const Configuration &config ){
  

  //I need to keep track the output ports for each router during build
  vector<int> outport(_size, 0);
  gAnyNetInPortToPrevRouter.assign(_size, vector<int>());
  gAnyNetNodeToOutPort.assign(_size, map<int, int>());
  gAnyNetNodeToRouter = node_list;

  if(!_quiet) cout<<"==========================Node to Router =====================\n";
  //adding the injection/ejection chanenls first
  map<int,   map<int, pair<int,int> > >::iterator niter;
  for(niter = router_list[0].begin(); niter!=router_list[0].end(); niter++){
    map<int,   map<int, pair<int,int> > >::iterator riter = router_list[1].find(niter->first);
    //calculate radix
    int radix = niter->second.size()+riter->second.size();
    int node = niter->first;
    if(!_quiet) cout<<"router "<<node<<" radix "<<radix<<endl;
    //decalre the routers 
    ostringstream router_name;
    router_name << "router";
    router_name << "_" <<  node ;
    _routers[node] = Router::NewRouter( config, this, router_name.str( ), 
    					node, radix, radix );
    _timed_modules.push_back(_routers[node]);
    //add injeciton ejection channels
    map<int, pair<int,int> >::iterator nniter;
    for(nniter = niter->second.begin();nniter!=niter->second.end(); nniter++){
      int link = nniter->first;
      //add the outport port assined to the map
      (niter->second)[link].first = outport[node];
      gAnyNetNodeToOutPort[node][link] = outport[node];
      outport[node]++;
      if(!_quiet) cout<<"\t connected to node "<<link<<" at outport "<<nniter->second.first
	  <<" lat "<<nniter->second.second<<endl;
      _inject[link]->SetLatency(nniter->second.second);
      _inject_cred[link]->SetLatency(nniter->second.second);
      _eject[link]->SetLatency(nniter->second.second);
      _eject_cred[link]->SetLatency(nniter->second.second);

      _routers[node]->AddInputChannel( _inject[link], _inject_cred[link] );
      gAnyNetInPortToPrevRouter[node].push_back(-1); // local injection port
      _routers[node]->AddOutputChannel( _eject[link], _eject_cred[link] );
    }

  }

  if(!_quiet) cout<<"==========================Router to Router =====================\n";
  //add inter router channels
  //since there is no way to systematically number the channels we just start from 0
  //the map, is a mapping of output->input
  int channel_count = 0; 
  for(niter = router_list[0].begin(); niter!=router_list[0].end(); niter++){
    map<int,   map<int, pair<int,int> > >::iterator riter = router_list[1].find(niter->first);
    int node = niter->first;
    map<int, pair<int,int> >::iterator rriter;
    if(!_quiet) cout<<"router "<<node<<endl;
    for(rriter = riter->second.begin();rriter!=riter->second.end(); rriter++){
      int other_node = rriter->first;
      int link = channel_count;
      //add the outport port assined to the map
      (riter->second)[other_node].first = outport[node];
      outport[node]++;
      if(!_quiet) cout<<"\t connected to router "<<other_node<<" using link "<<link
	  <<" at outport "<<rriter->second.first
	  <<" lat "<<rriter->second.second<<endl;

      _chan[link]->SetLatency(rriter->second.second);
      _chan_cred[link]->SetLatency(rriter->second.second);

      _routers[node]->AddOutputChannel( _chan[link], _chan_cred[link] );
      _routers[other_node]->AddInputChannel( _chan[link], _chan_cred[link]);
      gAnyNetInPortToPrevRouter[other_node].push_back(node);
      channel_count++;
    }
  }

  string rt_file = config.GetStr("routing_table_file");
  if(!rt_file.empty()) {
    loadExternalRoutingTable(rt_file);
  } else {
    gHasExtRoutingTable = false;
    buildRoutingTable();
  }

}


void AnyNet::RegisterRoutingFunctions() {
  gRoutingFunctionMap["min_anynet"] = &min_anynet;
  gRoutingFunctionMap["table_adapt_anynet"] = &table_adapt_anynet;
}

void AnyNet::loadExternalRoutingTable( const string &rt_file ) {
  gExtRoutingTable.clear();
  gExtInjectVCs.clear();
  gHasExtRoutingTable = true;

  ifstream in(rt_file.c_str());
  if(!in.is_open()) {
    cout << "AnyNet: cannot open routing_table_file " << rt_file << endl;
    exit(-1);
  }
  string line;
  while(getline(in, line)) {
    if(line.empty() || line[0] == '#') continue;
    istringstream iss(line);
    string tag;
    if(!(iss >> tag)) continue;
    if(tag == "I") {
      int src_n, dst_n, vb, ve;
      if(iss >> src_n >> dst_n >> vb >> ve) {
	gExtInjectVCs[_PackInjectKey(src_n, dst_n)] = make_pair(vb, ve);
      }
    } else if(tag == "R") {
      int cur_r, dst_n, prev_r, in_vc;
      string colon;
      if(!(iss >> cur_r >> dst_n >> prev_r >> in_vc >> colon)) continue;
      vector<_TableCand> cands;
      int nxt_r, vb, ve;
      while(iss >> nxt_r >> vb >> ve) {
	int out_p = -1;
	if(nxt_r == -1) {
	  assert(gAnyNetNodeToOutPort[cur_r].count(dst_n) > 0);
	  out_p = gAnyNetNodeToOutPort[cur_r][dst_n];
	} else {
	  assert(router_list[1][cur_r].count(nxt_r) > 0);
	  out_p = router_list[1][cur_r][nxt_r].first;
	}
	cands.push_back(_TableCand{out_p, vb, ve});
      }
      if(!cands.empty()) {
	gExtRoutingTable[_PackRouteKey(cur_r, dst_n, prev_r, in_vc)] = cands;
      }
    }
  }
}

void table_adapt_anynet( const Router *r, const Flit *f, int in_channel,
			 OutputSet *outputs, bool inject ){
  assert(gHasExtRoutingTable);
  outputs->Clear();

  if(inject) {
    int vcBegin = 0, vcEnd = gNumVCs - 1;
    unordered_map<uint64_t, pair<int, int> >::const_iterator it =
      gExtInjectVCs.find(_PackInjectKey(f->src, f->dest));
    if(it != gExtInjectVCs.end()) {
      vcBegin = it->second.first;
      vcEnd = it->second.second;
    }
    if(vcBegin < 0) vcBegin = 0;
    if(vcEnd >= gNumVCs) vcEnd = gNumVCs - 1;
    outputs->AddRange(-1, vcBegin, vcEnd);
    return;
  }

  int cur_r = r->GetID();
  // Local ejection check
  map<int, int>::const_iterator eject_it = gAnyNetNodeToOutPort[cur_r].find(f->dest);
  if(eject_it != gAnyNetNodeToOutPort[cur_r].end()) {
    outputs->AddRange(eject_it->second, 0, gNumVCs - 1, 0);
    return;
  }

  assert(in_channel >= 0 && in_channel < (int)gAnyNetInPortToPrevRouter[cur_r].size());
  int prev_r = gAnyNetInPortToPrevRouter[cur_r][in_channel];
  int in_vc = f->vc;

  const vector<_TableCand> *cands = NULL;
  unordered_map<uint64_t, vector<_TableCand> >::const_iterator it;
  // 4-level hierarchical lookup: exact -> (prev_r, any_vc) -> (any_port, in_vc) -> (any_port, any_vc)
  it = gExtRoutingTable.find(_PackRouteKey(cur_r, f->dest, prev_r, in_vc));
  if(it == gExtRoutingTable.end()) {
    it = gExtRoutingTable.find(_PackRouteKey(cur_r, f->dest, prev_r, -1));
  }
  if(it == gExtRoutingTable.end()) {
    it = gExtRoutingTable.find(_PackRouteKey(cur_r, f->dest, -2, in_vc));
  }
  if(it == gExtRoutingTable.end()) {
    it = gExtRoutingTable.find(_PackRouteKey(cur_r, f->dest, -2, -1));
  }
  if(it == gExtRoutingTable.end()) {
    cout << "table_adapt_anynet ERROR: missing entry cur_r=" << cur_r
	 << " dst=" << f->dest << " prev_r=" << prev_r
	 << " in_vc=" << in_vc << endl;
    assert(false);
  }
  cands = &(it->second);

  // Mode 2: exact mirror of official spcl/LASH-PAT adaptive_selection.cpp
  // Picks ONE SINGLE (out_port, vc, vc) maximizing downstream free credits (min used credits)
  if(gTableSFMode == 2) {
    int best_free = -1;
    int best_port = (*cands)[0].out_port;
    int best_vc = max(0, (*cands)[0].vc_begin);
    for(size_t i = 0; i < cands->size(); ++i) {
      const _TableCand &c = (*cands)[i];
      int vb = max(0, c.vc_begin);
      int ve = min(gNumVCs - 1, c.vc_end);
      for(int v = vb; v <= ve; ++v) {
	int fc = r->GetFreeCreditForVC(c.out_port, v);
	if(fc > best_free) {
	  best_free = fc;
	  best_port = c.out_port;
	  best_vc = v;
	}
      }
    }
    outputs->AddRange(best_port, best_vc, best_vc, 0);
    return;
  }

  if(cands->size() == 1) {
    const _TableCand &c = (*cands)[0];
    int vb = max(0, c.vc_begin);
    int ve = min(gNumVCs - 1, c.vc_end);
    outputs->AddRange(c.out_port, vb, ve, 0);
    return;
  }

  static uint32_t rr_counter = 0;
  uint32_t base_rot = rr_counter++;
  const int n_cands = (int)cands->size();

  for(int i = 0; i < n_cands; ++i) {
    const _TableCand &c = (*cands)[i];
    int vb = max(0, c.vc_begin);
    int ve = min(gNumVCs - 1, c.vc_end);
    int score = 0;
    if(gTableSFMode > 0) {
      int best_vc_score = 0;
      int sum_free = 0;
      for(int v = vb; v <= ve; ++v) {
	int free_c = r->GetFreeCreditForVC(c.out_port, v);
	if(free_c < 0) free_c = 0;
	bool avail = r->IsVCAvailable(c.out_port, v);
	int vs = (avail ? 256 : 0) + free_c;
	if(vs > best_vc_score) best_vc_score = vs;
	sum_free += free_c;
      }
      score = best_vc_score * 16 + min(sum_free, 15);
    }
    int tie = (int)((base_rot + (uint32_t)i) % (uint32_t)n_cands);
    // Strictly unique non-negative priority so OutputSet::set never drops ties
    int pri = score * 256 + tie;
    outputs->AddRange(c.out_port, vb, ve, pri);
  }
}

void min_anynet( const Router *r, const Flit *f, int in_channel, 
		 OutputSet *outputs, bool inject ){
  int out_port=-1;
  if(!inject){
    assert(global_routing_table[r->GetID()].count(f->dest)!=0);
    out_port=global_routing_table[r->GetID()][f->dest];
  }
 

  int vcBegin = 0, vcEnd = gNumVCs-1;
  if ( f->type == Flit::READ_REQUEST ) {
    vcBegin = gReadReqBeginVC;
    vcEnd   = gReadReqEndVC;
  } else if ( f->type == Flit::WRITE_REQUEST ) {
    vcBegin = gWriteReqBeginVC;
    vcEnd   = gWriteReqEndVC;
  } else if ( f->type ==  Flit::READ_REPLY ) {
    vcBegin = gReadReplyBeginVC;
    vcEnd   = gReadReplyEndVC;
  } else if ( f->type ==  Flit::WRITE_REPLY ) {
    vcBegin = gWriteReplyBeginVC;
    vcEnd   = gWriteReplyEndVC;
  }

  outputs->Clear( );

  outputs->AddRange( out_port , vcBegin, vcEnd );
}

void AnyNet::buildRoutingTable(){
  if(!_quiet) cout<<"========================== Routing table  =====================\n";  
  routing_table.resize(_size);
  for(int i = 0; i<_size; i++){
    route(i);
  }
  global_routing_table = &routing_table[0];
}


//11/7/2012
//basically djistra's, tested on a large dragonfly anynet configuration
void AnyNet::route(int r_start){
  int* dist = new int[_size];
  int* prev = new int[_size];
  set<int> rlist;
  for(int i = 0; i<_size; i++){
    dist[i] =  numeric_limits<int>::max();
    prev[i] = -1;
    rlist.insert(i);
  }
  dist[r_start] = 0;
  while(!rlist.empty()){
    //find min 
    int min_dist = numeric_limits<int>::max();
    int min_cand = -1;
    for(set<int>::iterator i = rlist.begin();
	i!=rlist.end();
	i++){
      if(dist[*i]<min_dist){
	min_dist = dist[*i];
	min_cand = *i;
      }
    }
    rlist.erase(min_cand);

    //neighbor
    for(map<int,pair<int,int> >::iterator i = router_list[1][min_cand].begin(); 
	i!=router_list[1][min_cand].end(); 
	i++){
      int new_dist = dist[min_cand] + i->second.second;//distance is hops not cycles
      if(new_dist < dist[i->first]){
	dist[i->first] = new_dist;
	prev[i->first] = min_cand;
      }
    }
  }
  
  //post process from the prev list
  for(int i = 0; i<_size; i++){
    if(prev[i] ==-1){ //self
      assert(i == r_start);
      for(map<int, pair<int, int> >::iterator iter = router_list[0][i].begin();
	  iter!=router_list[0][i].end();
	  iter++){
	routing_table[r_start][iter->first]=iter->second.first;
	//cout<<"node "<<iter->first<<" port "<< iter->second.first<<endl;
      }
    } else {
      int distance=0;
      int neighbor=i;
      while(prev[neighbor]!=r_start){
	assert(router_list[1][neighbor].count(prev[neighbor])>0);
	distance+=router_list[1][prev[neighbor]][neighbor].second;//REVERSE lat
	neighbor= prev[neighbor];
      }
      distance+=router_list[1][prev[neighbor]][neighbor].second;//lat

      assert( router_list[1][r_start].count(neighbor)!=0);
      int port = router_list[1][r_start][neighbor].first;
      for(map<int, pair<int,int> >::iterator iter = router_list[0][i].begin();
	  iter!=router_list[0][i].end();
	  iter++){
	routing_table[r_start][iter->first]=port;
	//cout<<"node "<<iter->first<<" port "<< port<<" dist "<<distance<<endl;
      }
    }
  }
}


void AnyNet::readFile(){

  ifstream network_list;
  string line;
  enum ParseState{HEAD_TYPE=0,
		  HEAD_ID,
		  BODY_TYPE, 
		  BODY_ID,
		  LINK_WEIGHT};
  enum ParseType{NODE=0,
		 ROUTER,
		 UNKNOWN};

  network_list.open(file_name.c_str());
  if(!network_list.is_open()){
    cout<<"Anynet:can't open network file "<<file_name<<endl;
    exit(-1);
  }
  
  //loop through the entire file
  while(!network_list.eof()){
    getline(network_list,line);
    if(line==""){
      continue;
    }

    ParseState state=HEAD_TYPE;
    //position to parse out white sspace
    int pos = 0;
    int next_pos=-1;
    string temp;
    //the first node and its type
    int head_id = -1;
    ParseType head_type = UNKNOWN;
    //stuff that head are linked to
    ParseType body_type = UNKNOWN;
    int body_id = -1;
    int link_weight = 1;

    do{

      //skip empty spaces
      next_pos = line.find(" ",pos);
      temp = line.substr(pos,next_pos-pos);
      pos = next_pos+1;
      if(temp=="" || temp==" "){
	continue;
      }

      switch(state){
      case HEAD_TYPE:
	if(temp=="router"){
	  head_type = ROUTER;
	} else if (temp == "node"){
	  head_type = NODE;
	} else {
	  cout<<"Anynet:Unknow head of line type "<<temp<<"\n";
	  assert(false);
	}
	state=HEAD_ID;
	break;
      case HEAD_ID:
	//need better error check
	head_id = atoi(temp.c_str());

	//intialize router structures
	if(router_list[NODE].count(head_id) == 0){
	  router_list[NODE][head_id] = map<int, pair<int,int> >();
	}
	if(router_list[ROUTER].count(head_id) == 0){
	  router_list[ROUTER][head_id] = map<int, pair<int,int> >();
	}  

	state=BODY_TYPE;
	break;
      case LINK_WEIGHT:
	if(temp=="router"||
	   temp == "node"){
	  //ignore
	} else {
	  link_weight= atoi(temp.c_str());
	  router_list[head_type][head_id][body_id].second=link_weight;
	  break;
	}
	//intentionally letting it flow through
      case BODY_TYPE:
	if(temp=="router"){
	  body_type = ROUTER;
	} else if (temp == "node"){
	  body_type = NODE;
	} else {
	  cout<<"Anynet:Unknow body type "<<temp<<"\n";
	  assert(false);
	}
	state=BODY_ID;
	break;
      case BODY_ID:
	body_id = atoi(temp.c_str());	
	//intialize router structures if necessary
	if(body_type==ROUTER){
	  if(router_list[NODE].count(body_id) ==0){
	    router_list[NODE][body_id] = map<int, pair<int,int> >();
	  }
	  if(router_list[ROUTER].count(body_id) == 0){
	    router_list[ROUTER][body_id] = map<int, pair<int,int> >();
	  }
	}

	if(head_type==NODE && body_type==NODE){ 

	  cout<<"Anynet:Cannot connect node to node "<<temp<<"\n";
	  assert(false);

	} else if(head_type==NODE && body_type==ROUTER){

	  if(node_list.count(head_id)!=0 &&
	     node_list[head_id]!=body_id){
	    cout<<"Anynet:Node "<<body_id<<" trying to connect to multiple router "
		<<body_id<<" and "<<node_list[head_id]<<endl;
	    assert(false);
	  }
	  node_list[head_id]=body_id;
	  router_list[NODE][body_id][head_id]=pair<int, int>(-1,1);

	} else if(head_type==ROUTER && body_type==NODE){
	  //insert and check node
	  if(node_list.count(body_id) != 0 &&
	     node_list[body_id]!=head_id){
	    cout<<"Anynet:Node "<<body_id<<" trying to connect to multiple router "
		<<body_id<<" and "<<node_list[head_id]<<endl;
	    assert(false);
	  }
	  node_list[body_id] = head_id;
	  router_list[NODE][head_id][body_id]=pair<int, int>(-1,1);

	} else if(head_type==ROUTER && body_type==ROUTER){
	  router_list[ROUTER][head_id][body_id]=pair<int, int>(-1,1);
	  if(router_list[ROUTER][body_id].count(head_id)==0){
	    router_list[ROUTER][body_id][head_id]=pair<int, int>(-1,1);
	  }
	}
	state=LINK_WEIGHT;
	break ;
      default:
	cout<<"Anynet:Unknow parse state\n";
	assert(false);
	break;
      }

    } while(pos!=0);
    if(state!=LINK_WEIGHT &&
       state!=BODY_TYPE){
      cout<<"Anynet:Incomplete parse of the line: "<<line<<endl;
    }

  }

  //map verification, make sure the information contained in both maps
  //are the same
  assert(router_list[0].size() == router_list[1].size());

  //traffic generator assumes node list is sequential and starts at 0
  vector<int> node_check;
  for(map<int,int>::iterator i = node_list.begin();
      i!=node_list.end();
      i++){
    node_check.push_back(i->first);
  }
  sort(node_check.begin(), node_check.end());
  for(size_t i = 0; i<node_check.size(); i++){
    if((size_t)node_check[i] != i){
      cout<<"Anynet:booksim trafficmanager assumes sequential node numbering starting at 0\n";
      assert(false);
    }
  }
  
}

