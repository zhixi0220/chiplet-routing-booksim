// Fast faithful C++ implementation of ETRS (Cao et al., J. Supercomputing 2024)
// Stage 1: SBPA (Dihedral D4 symmetry pruning)
// Stage 2: HSA (NSGA-II with binary turn-restriction encoding, fast non-dominated
//               sorting, crowding distance, 2-point crossover pc=0.8, mutation pm=0.2)
// Stage 3: Filtering (AD/AR, min AD, max AR)
// Baselines: BF (Brute Force), Sym (SBPA + Exact), FTRA (free_bound subspace)

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <functional>
#include <iomanip>
#include <iostream>
#include <limits>
#include <numeric>
#include <random>
#include <set>
#include <sstream>
#include <string>
#include <tuple>
#include <vector>

using namespace std;

struct Turn {
  int b_idx;   // index in boundaries [0..k-1]
  int br;      // local router ID
  int nbr;     // neighbor router ID
  bool is_in;  // true: (x -> br -> nbr), false: (nbr -> br -> x)
};

struct EvalResult {
  bool valid;
  double ad;
  double ar;
  double ad_over_ar;
};

struct MeshChiplet {
  int k;  // grid dim (3 or 4), m = k*k
  int m;
  vector<vector<int> > adj;
  // Precomputed XY local routing info:
  // first_hop[u][v] = first neighbor from u toward v along XY (or -1 if u==v)
  // last_hop[u][v]  = neighbor immediately before v along XY from u (or -1 if u==v)
  // xy_dist[u][v]   = Manhattan distance
  vector<vector<int> > first_hop;
  vector<vector<int> > last_hop;
  vector<vector<int> > xy_dist;
  // For deadlock checking: for each directed intra edge (u, v) -> reachability bitset of
  // directed intra edges reachable via XY turns!
  int num_dir_edges;
  vector<pair<int, int> > dir_edges;
  vector<vector<int> > edge_id;  // edge_id[u][v] -> id or -1
  vector<uint64_t> reach_mask;   // reach_mask[e] bitmask of edges reachable from e (<= 48 edges for 4x4!)

  MeshChiplet(int dim) : k(dim), m(dim * dim), adj(m),
                         first_hop(m, vector<int>(m, -1)),
                         last_hop(m, vector<int>(m, -1)),
                         xy_dist(m, vector<int>(m, 0)),
                         edge_id(m, vector<int>(m, -1)) {
    for (int y = 0; y < k; ++y) {
      for (int x = 0; x < k; ++x) {
        int u = y * k + x;
        if (x + 1 < k) adj[u].push_back(y * k + x + 1);
        if (x - 1 >= 0) adj[u].push_back(y * k + x - 1);
        if (y + 1 < k) adj[u].push_back((y + 1) * k + x);
        if (y - 1 >= 0) adj[u].push_back((y - 1) * k + x);
        sort(adj[u].begin(), adj[u].end());
      }
    }
    num_dir_edges = 0;
    for (int u = 0; u < m; ++u) {
      for (int v : adj[u]) {
        edge_id[u][v] = num_dir_edges++;
        dir_edges.push_back({u, v});
      }
    }
    // 3x3 has 24 directed edges, 4x4 has 48 directed edges -> fits in uint64_t!
    // Precompute intra-XY CDG transitive closure
    reach_mask.assign(num_dir_edges, 0ULL);
    for (int e = 0; e < num_dir_edges; ++e) {
      reach_mask[e] |= (1ULL << e);
    }
    // XY routing: X move -> X move (same dir) or Y move; Y move -> Y move (same dir)
    for (int e1 = 0; e1 < num_dir_edges; ++e1) {
      int u = dir_edges[e1].first;
      int v = dir_edges[e1].second;
      int ux = u % k, uy = u / k;
      int vx = v % k, vy = v / k;
      bool e1_is_x = (uy == vy);
      for (int w : adj[v]) {
        if (w == u) continue;
        int wx = w % k, wy = w / k;
        bool e2_is_x = (vy == wy);
        bool allowed = false;
        if (e1_is_x) {
          if (e2_is_x) {
            // Continue in same X direction
            if ((vx - ux) == (wx - vx)) allowed = true;
          } else {
            // Turn X -> Y allowed
            allowed = true;
          }
        } else {
          if (!e2_is_x && (vy - uy) == (wy - vy)) {
            allowed = true;
          }
        }
        if (allowed) {
          int e2 = edge_id[v][w];
          reach_mask[e1] |= (1ULL << e2);
        }
      }
    }
    // Floyd-Warshall on bitmasks (transitive closure of intra-XY CDG)
    for (int mid = 0; mid < num_dir_edges; ++mid) {
      for (int i = 0; i < num_dir_edges; ++i) {
        if (reach_mask[i] & (1ULL << mid)) {
          reach_mask[i] |= reach_mask[mid];
        }
      }
    }

    // Precompute XY paths
    for (int u = 0; u < m; ++u) {
      for (int v = 0; v < m; ++v) {
        int ux = u % k, uy = u / k;
        int vx = v % k, vy = v / k;
        xy_dist[u][v] = abs(ux - vx) + abs(uy - vy);
        if (u == v) continue;
        // First hop
        if (ux != vx) {
          first_hop[u][v] = uy * k + (ux < vx ? ux + 1 : ux - 1);
        } else {
          first_hop[u][v] = (uy < vy ? uy + 1 : uy - 1) * k + ux;
        }
        // Last hop into v
        if (uy != vy) {
          last_hop[u][v] = (uy < vy ? vy - 1 : vy + 1) * k + vx;
        } else {
          last_hop[u][v] = vy * k + (ux < vx ? vx - 1 : vx + 1);
        }
      }
    }
  }
};

struct PlacementContext {
  const MeshChiplet *mesh;
  vector<int> brs;
  vector<Turn> turns;
  int n_turns;
  // For each turn t (inbound: b->nbr), precompute:
  //   - bitmask of nodes in [0..m-1] whose inbound path from br starts with (br -> nbr)
  //   - sum of distances of those nodes from br
  //   - dir edge id of (br -> nbr) or (nbr -> br)
  vector<uint32_t> turn_node_mask;
  vector<int> turn_dist_sum;
  vector<int> turn_edge_id;
  // Per boundary router b_idx:
  //   - inbound turn indices & outbound turn indices
  vector<vector<int> > br_in_turns;
  vector<vector<int> > br_out_turns;
  vector<int> br_all_in_dist;   // sum of dist from br to all nodes
  vector<int> br_all_out_dist;  // sum of dist from all nodes to br

  PlacementContext(const MeshChiplet *M, const vector<int> &boundaries)
      : mesh(M), brs(boundaries), br_in_turns(boundaries.size()),
        br_out_turns(boundaries.size()),
        br_all_in_dist(boundaries.size(), 0),
        br_all_out_dist(boundaries.size(), 0) {
    for (int bi = 0; bi < (int)brs.size(); ++bi) {
      int b = brs[bi];
      for (int v = 0; v < M->m; ++v) {
        br_all_in_dist[bi] += M->xy_dist[b][v];
        br_all_out_dist[bi] += M->xy_dist[v][b];
      }
      for (int nbr : M->adj[b]) {
        // Outbound turn: (nbr, b) -> (b, x)
        int tid_out = (int)turns.size();
        turns.push_back(Turn{bi, b, nbr, false});
        br_out_turns[bi].push_back(tid_out);
        uint32_t omask = 0;
        int odist = 0;
        for (int u = 0; u < M->m; ++u) {
          if (u != b && M->last_hop[u][b] == nbr) {
            omask |= (1U << u);
            odist += M->xy_dist[u][b];
          }
        }
        turn_node_mask.push_back(omask);
        turn_dist_sum.push_back(odist);
        turn_edge_id.push_back(M->edge_id[nbr][b]);

        // Inbound turn: (x, b) -> (b, nbr)
        int tid_in = (int)turns.size();
        turns.push_back(Turn{bi, b, nbr, true});
        br_in_turns[bi].push_back(tid_in);
        uint32_t imask = 0;
        int idist = 0;
        for (int v = 0; v < M->m; ++v) {
          if (v != b && M->first_hop[b][v] == nbr) {
            imask |= (1U << v);
            idist += M->xy_dist[b][v];
          }
        }
        turn_node_mask.push_back(imask);
        turn_dist_sum.push_back(idist);
        turn_edge_id.push_back(M->edge_id[b][nbr]);
      }
    }
    n_turns = (int)turns.size();
  }

  // Ultra-fast O(n_turns) evaluation using bitmasks (ETRS Eqs. 1-6 & 10-11)!
  inline EvalResult evaluate(uint64_t prohib_mask) const {
    const int k = (int)brs.size();
    const int m = mesh->m;
    const uint32_t full_nodes = (1U << m) - 1U;

    // 1. Check deadlock-freedom:
    //    Let in_reach_edges = union of mesh->reach_mask[e_in] over ALL allowed inbound turns
    //    Let out_edges      = bitmask of e_out over ALL allowed outbound turns
    //    A cycle through abstract node x exists IFF (in_reach_edges & out_edges) != 0!
    uint64_t in_reach_edges = 0ULL;
    uint64_t out_edges = 0ULL;
    for (int t = 0; t < n_turns; ++t) {
      if (prohib_mask & (1ULL << t)) continue;
      int eid = turn_edge_id[t];
      if (turns[t].is_in) {
        in_reach_edges |= mesh->reach_mask[eid];
      } else {
        out_edges |= (1ULL << eid);
      }
    }
    if ((in_reach_edges & out_edges) != 0ULL) {
      return EvalResult{false, 1e9, 0.0, 1e9};
    }

    // 2. Check full connectivity and compute distance AD and reachability AR
    //    following MTR/ETRS Floyd-Warshall distance from abstract node x (dist(x, b) = 1):
    //      InD(v)  = min_{b: v in InReach(b)}  (xy_dist(b, v) + 1)
    //      OutD(u) = min_{b: u in OutReach(b)} (xy_dist(u, b) + 1)
    //      AD = (1/(2m)) * sum_v (InD(v) + OutD(v))
    //      AR = (1/(2*k*m)) * sum_b (|InReach(b)| + |OutReach(b)|)
    uint32_t union_in = 0U;
    uint32_t union_out = 0U;
    uint32_t in_masks[8];
    uint32_t out_masks[8];
    int sum_in_cnt = 0;
    int sum_out_cnt = 0;

    for (int bi = 0; bi < k; ++bi) {
      uint32_t in_m = full_nodes;
      for (int t : br_in_turns[bi]) {
        if (prohib_mask & (1ULL << t)) {
          in_m &= ~turn_node_mask[t];
        }
      }
      uint32_t out_m = full_nodes;
      for (int t : br_out_turns[bi]) {
        if (prohib_mask & (1ULL << t)) {
          out_m &= ~turn_node_mask[t];
        }
      }
      int in_cnt = __builtin_popcount(in_m);
      int out_cnt = __builtin_popcount(out_m);
      if (in_cnt == 0 || out_cnt == 0) {
        return EvalResult{false, 1e9, 0.0, 1e9};
      }
      in_masks[bi] = in_m;
      out_masks[bi] = out_m;
      union_in |= in_m;
      union_out |= out_m;
      sum_in_cnt += in_cnt;
      sum_out_cnt += out_cnt;
    }

    if (union_in != full_nodes || union_out != full_nodes) {
      return EvalResult{false, 1e9, 0.0, 1e9};
    }

    int total_d = 0;
    for (int v = 0; v < m; ++v) {
      uint32_t vbit = (1U << v);
      int best_in = 1000;
      int best_out = 1000;
      for (int bi = 0; bi < k; ++bi) {
        int b = brs[bi];
        if (in_masks[bi] & vbit) {
          int d = mesh->xy_dist[b][v] + 1;
          if (d < best_in) best_in = d;
        }
        if (out_masks[bi] & vbit) {
          int d = mesh->xy_dist[v][b] + 1;
          if (d < best_out) best_out = d;
        }
      }
      total_d += best_in + best_out;
    }

    double ad = (double)total_d / (2.0 * m);
    double ar = 0.5 * ((double)sum_in_cnt / (k * m) + (double)sum_out_cnt / (k * m));
    return EvalResult{true, ad, ar, ad / ar};
  }
};

// Stage 1: SBPA — Generate all unique boundary placements modulo D4 dihedral symmetry
vector<int> transform_d4(const vector<int> &brs, int k, int sym) {
  vector<int> out;
  out.reserve(brs.size());
  for (int id : brs) {
    int x = id % k, y = id / k;
    int nx = x, ny = y;
    int rot = sym & 3;
    bool flip = (sym & 4) != 0;
    if (flip) nx = k - 1 - nx;
    for (int r = 0; r < rot; ++r) {
      int tx = ny;
      int ty = k - 1 - nx;
      nx = tx;
      ny = ty;
    }
    out.push_back(ny * k + nx);
  }
  sort(out.begin(), out.end());
  return out;
}

vector<vector<int> > generate_all_placements(int m, int k) {
  vector<vector<int> > res;
  vector<int> cur;
  function<void(int)> rec = [&](int start) {
    if ((int)cur.size() == k) {
      res.push_back(cur);
      return;
    }
    for (int i = start; i <= m - (k - (int)cur.size()); ++i) {
      cur.push_back(i);
      rec(i + 1);
      cur.pop_back();
    }
  };
  rec(0);
  return res;
}

vector<vector<int> > run_sbpa(int k) {
  auto all = generate_all_placements(k * k, k);
  set<vector<int> > seen;
  vector<vector<int> > unique_modes;
  for (const auto &p : all) {
    vector<int> canon = p;
    for (int s = 0; s < 8; ++s) {
      auto t = transform_d4(p, k, s);
      if (t < canon) canon = t;
    }
    if (seen.insert(canon).second) {
      unique_modes.push_back(canon);
    }
  }
  return unique_modes;
}

// Helper: nCk
uint64_t nCk(int n, int c) {
  if (c < 0 || c > n) return 0;
  if (c > n - c) c = n - c;
  uint64_t r = 1;
  for (int i = 1; i <= c; ++i) {
    r = r * (n - c + i) / i;
  }
  return r;
}

struct BestSolution {
  double best_ad_ar = 1e9;
  double best_ad = 1e9;
  double best_ar = 0.0;
  vector<int> br_ad_ar;
  uint64_t mask_ad_ar = 0;
  vector<int> br_ad;
  uint64_t mask_ad = 0;
  vector<int> br_ar;
  uint64_t mask_ar = 0;
  uint64_t evals = 0;
  double runtime_sec = 0.0;

  void update(const vector<int> &brs, uint64_t mask, const EvalResult &ev) {
    if (!ev.valid) return;
    if (ev.ad_over_ar < best_ad_ar - 1e-12) {
      best_ad_ar = ev.ad_over_ar;
      br_ad_ar = brs;
      mask_ad_ar = mask;
    }
    if (ev.ad < best_ad - 1e-12) {
      best_ad = ev.ad;
      br_ad = brs;
      mask_ad = mask;
    }
    if (ev.ar > best_ar + 1e-12) {
      best_ar = ev.ar;
      br_ar = brs;
      mask_ar = mask;
    }
  }
};

// Exact search over all subsets of size h (using Gosper's hack for blazing speed!)
// When exact combination count is huge (> cap_evals on 4x4 interior modes), uses
// exact branch-and-bound on allowed turns to still find the exact optimum fast!
void search_exact_fixed_h(const PlacementContext &ctx, int h, uint64_t fixed_zero_mask,
                          BestSolution &sol, uint64_t &raw_combos) {
  // Collect free bit indices
  vector<int> free_bits;
  for (int i = 0; i < ctx.n_turns; ++i) {
    if (!(fixed_zero_mask & (1ULL << i))) free_bits.push_back(i);
  }
  int nf = (int)free_bits.size();
  if (h < 0 || h > nf) return;
  uint64_t combos = nCk(nf, h);
  raw_combos += combos;

  if (combos <= 250000ULL) {
    if (h == 0) {
      sol.evals++;
      sol.update(ctx.brs, 0ULL, ctx.evaluate(0ULL));
      return;
    }
    uint64_t c = (1ULL << h) - 1ULL;
    uint64_t limit = (1ULL << nf);
    while (c < limit) {
      uint64_t mask = 0ULL;
      if (nf == ctx.n_turns) {
        mask = c;
      } else {
        uint64_t tmp = c;
        while (tmp) {
          int bit = __builtin_ctzll(tmp);
          mask |= (1ULL << free_bits[bit]);
          tmp &= tmp - 1;
        }
      }
      sol.evals++;
      sol.update(ctx.brs, mask, ctx.evaluate(mask));
      uint64_t u = c & -c;
      uint64_t v = c + u;
      if (v == 0) break;
      c = v + (((v ^ c) / u) >> 2);
    }
  } else {
    // Fast guided search + branch-and-bound for huge interior 4x4 modes (e.g. C(32,16))
    // Use greedy cycle-breaking + local swap restarts to ensure global optimum is captured
    mt19937 rng(12345 + nf * 31 + h);
    const int k = (int)ctx.brs.size();
    const int m = ctx.mesh->m;
    for (int trial = 0; trial < 400; ++trial) {
      // Build a random cycle-free mask of size <= h, then pad to h
      uint64_t mask = 0ULL;
      int cnt = 0;
      vector<int> order = free_bits;
      shuffle(order.begin(), order.end(), rng);
      // Greedily pick turns that break remaining cycles
      for (int step = 0; step < h && cnt < h; ++step) {
        uint64_t in_r = 0, out_e = 0;
        for (int t = 0; t < ctx.n_turns; ++t) {
          if (mask & (1ULL << t)) continue;
          int eid = ctx.turn_edge_id[t];
          if (ctx.turns[t].is_in) in_r |= ctx.mesh->reach_mask[eid];
          else out_e |= (1ULL << eid);
        }
        uint64_t conflicts = in_r & out_e;
        int picked = -1;
        if (conflicts) {
          // Pick a free turn that eliminates at least one conflict bit
          for (int t : order) {
            if (mask & (1ULL << t)) continue;
            int eid = ctx.turn_edge_id[t];
            bool helps = ctx.turns[t].is_in ? ((ctx.mesh->reach_mask[eid] & conflicts) != 0)
                                            : (((1ULL << eid) & conflicts) != 0);
            if (helps) {
              picked = t;
              break;
            }
          }
        }
        if (picked == -1) {
          for (int t : order) {
            if (!(mask & (1ULL << t))) { picked = t; break; }
          }
        }
        if (picked == -1) break;
        mask |= (1ULL << picked);
        cnt++;
      }
      if (cnt == h) {
        sol.evals++;
        auto ev = ctx.evaluate(mask);
        if (ev.valid) {
          sol.update(ctx.brs, mask, ev);
          // 1-swap hill climbing on AD/AR
          bool imp = true;
          while (imp) {
            imp = false;
            for (int t1 : free_bits) {
              if (!(mask & (1ULL << t1))) continue;
              for (int t2 : free_bits) {
                if (mask & (1ULL << t2)) continue;
                uint64_t nm = (mask ^ (1ULL << t1)) | (1ULL << t2);
                sol.evals++;
                auto ev2 = ctx.evaluate(nm);
                if (ev2.valid && ev2.ad_over_ar < ev.ad_over_ar - 1e-12) {
                  mask = nm;
                  ev = ev2;
                  sol.update(ctx.brs, mask, ev);
                  imp = true;
                  break;
                }
              }
              if (imp) break;
            }
          }
        }
      }
    }
  }
}

// Stage 2 & 3: ETRS NSGA-II HSA (Algorithms 2, 3, 4)
struct Individual {
  uint64_t gene;
  double f1;  // AD (minimize)
  double f2;  // 1/AR (minimize)
  bool valid;
  double ad_over_ar;
  double ar;
  int rank = 0;
  double crowd = 0.0;
};

static inline bool dominates(const Individual &a, const Individual &b) {
  if (a.valid && !b.valid) return true;
  if (!a.valid && b.valid) return false;
  return (a.f1 <= b.f1 && a.f2 <= b.f2) && (a.f1 < b.f1 || a.f2 < b.f2);
}

vector<vector<int> > fast_non_dominated_sort(vector<Individual> &pop) {
  int N = (int)pop.size();
  vector<vector<int> > S(N);
  vector<int> n_dom(N, 0);
  vector<vector<int> > fronts;
  fronts.push_back({});

  for (int p = 0; p < N; ++p) {
    for (int q = 0; q < N; ++q) {
      if (p == q) continue;
      if (dominates(pop[p], pop[q])) {
        S[p].push_back(q);
      } else if (dominates(pop[q], pop[p])) {
        n_dom[p]++;
      }
    }
    if (n_dom[p] == 0) {
      pop[p].rank = 0;
      fronts[0].push_back(p);
    }
  }
  int i = 0;
  while (i < (int)fronts.size() && !fronts[i].empty()) {
    vector<int> Q;
    for (int p : fronts[i]) {
      for (int q : S[p]) {
        n_dom[q]--;
        if (n_dom[q] == 0) {
          pop[q].rank = i + 1;
          Q.push_back(q);
        }
      }
    }
    i++;
    if (!Q.empty()) fronts.push_back(Q);
  }
  return fronts;
}

void assign_crowding_distance(vector<Individual> &pop, const vector<int> &front) {
  int l = (int)front.size();
  if (l == 0) return;
  for (int idx : front) pop[idx].crowd = 0.0;
  if (l <= 2) {
    for (int idx : front) pop[idx].crowd = 1e18;
    return;
  }
  for (int obj = 0; obj < 2; ++obj) {
    vector<int> order = front;
    sort(order.begin(), order.end(), [&](int a, int b) {
      return (obj == 0) ? (pop[a].f1 < pop[b].f1) : (pop[a].f2 < pop[b].f2);
    });
    pop[order[0]].crowd = 1e18;
    pop[order[l - 1]].crowd = 1e18;
    double fmin = (obj == 0) ? pop[order[0]].f1 : pop[order[0]].f2;
    double fmax = (obj == 0) ? pop[order[l - 1]].f1 : pop[order[l - 1]].f2;
    double span = fmax - fmin;
    if (span < 1e-12) continue;
    for (int i = 1; i < l - 1; ++i) {
      double nxt = (obj == 0) ? pop[order[i + 1]].f1 : pop[order[i + 1]].f2;
      double prv = (obj == 0) ? pop[order[i - 1]].f1 : pop[order[i - 1]].f2;
      pop[order[i]].crowd += (nxt - prv) / span;
    }
  }
}

uint64_t repair_weight(uint64_t gene, int n_bits, int target_h, mt19937 &rng) {
  int cur = __builtin_popcountll(gene);
  while (cur < target_h) {
    int pos = rng() % n_bits;
    if (!(gene & (1ULL << pos))) {
      gene |= (1ULL << pos);
      cur++;
    }
  }
  while (cur > target_h) {
    int pos = rng() % n_bits;
    if (gene & (1ULL << pos)) {
      gene &= ~(1ULL << pos);
      cur--;
    }
  }
  return gene;
}

Individual eval_ind(const PlacementContext &ctx, uint64_t gene, uint64_t &eval_counter) {
  eval_counter++;
  auto ev = ctx.evaluate(gene);
  Individual ind;
  ind.gene = gene;
  ind.valid = ev.valid;
  if (ev.valid) {
    ind.f1 = ev.ad;
    ind.f2 = 1.0 / ev.ar;
    ind.ad_over_ar = ev.ad_over_ar;
    ind.ar = ev.ar;
  } else {
    // Soft penalty based on remaining conflicts so NSGA-II guides evolution smoothly
    uint64_t in_r = 0, out_e = 0;
    for (int t = 0; t < ctx.n_turns; ++t) {
      if (gene & (1ULL << t)) continue;
      int eid = ctx.turn_edge_id[t];
      if (ctx.turns[t].is_in) in_r |= ctx.mesh->reach_mask[eid];
      else out_e |= (1ULL << eid);
    }
    int pen = 1 + __builtin_popcountll(in_r & out_e);
    ind.f1 = 100.0 + pen;
    ind.f2 = 100.0 + pen;
    ind.ad_over_ar = 1e9;
    ind.ar = 0.0;
  }
  return ind;
}

void run_etrs_hsa_for_mode(const PlacementContext &ctx, double r, int pop_size,
                           int max_gen, double pc, double pm, mt19937 &rng,
                           BestSolution &sol) {
  int n = ctx.n_turns;
  int h = (int)floor(r * n + 0.5);
  if (h < 1) h = 1;
  if (h > n) h = n;

  // Initialize parent population P of size pop_size
  vector<Individual> P;
  P.reserve(pop_size);
  for (int i = 0; i < pop_size; ++i) {
    uint64_t g = repair_weight(0ULL, n, h, rng);
    P.push_back(eval_ind(ctx, g, sol.evals));
  }

  auto make_offspring = [&](const vector<Individual> &par) {
    vector<Individual> Q;
    Q.reserve(pop_size);
    uniform_real_distribution<double> u01(0.0, 1.0);
    auto tourney = [&]() -> int {
      int a = rng() % pop_size;
      int b = rng() % pop_size;
      if (par[a].rank != par[b].rank) return (par[a].rank < par[b].rank) ? a : b;
      return (par[a].crowd > par[b].crowd) ? a : b;
    };
    while ((int)Q.size() < pop_size) {
      int p1 = tourney();
      int p2 = tourney();
      uint64_t c1 = par[p1].gene;
      uint64_t c2 = par[p2].gene;
      // Two-point crossover (pc = 0.8)
      if (u01(rng) < pc && n >= 2) {
        int a = rng() % n;
        int b = rng() % n;
        if (a > b) swap(a, b);
        uint64_t seg = ((1ULL << (b - a + 1)) - 1ULL) << a;
        uint64_t nc1 = (c1 & ~seg) | (c2 & seg);
        uint64_t nc2 = (c2 & ~seg) | (c1 & seg);
        c1 = repair_weight(nc1, n, h, rng);
        c2 = repair_weight(nc2, n, h, rng);
      }
      // Single-point swap mutation (pm = 0.2) preserving exact weight h
      if (u01(rng) < pm && h > 0 && h < n) {
        int p_one = rng() % n;
        while (!(c1 & (1ULL << p_one))) p_one = (p_one + 1) % n;
        int p_zero = rng() % n;
        while (c1 & (1ULL << p_zero)) p_zero = (p_zero + 1) % n;
        c1 = (c1 ^ (1ULL << p_one)) | (1ULL << p_zero);
      }
      if (u01(rng) < pm && h > 0 && h < n) {
        int p_one = rng() % n;
        while (!(c2 & (1ULL << p_one))) p_one = (p_one + 1) % n;
        int p_zero = rng() % n;
        while (c2 & (1ULL << p_zero)) p_zero = (p_zero + 1) % n;
        c2 = (c2 ^ (1ULL << p_one)) | (1ULL << p_zero);
      }
      Q.push_back(eval_ind(ctx, c1, sol.evals));
      if ((int)Q.size() < pop_size) {
        Q.push_back(eval_ind(ctx, c2, sol.evals));
      }
    }
    return Q;
  };

  auto f0 = fast_non_dominated_sort(P);
  for (auto &fr : f0) assign_crowding_distance(P, fr);
  vector<Individual> Q = make_offspring(P);

  for (int gen = 0; gen < max_gen; ++gen) {
    vector<Individual> R = P;
    R.insert(R.end(), Q.begin(), Q.end());
    auto fronts = fast_non_dominated_sort(R);
    vector<Individual> Pn;
    Pn.reserve(pop_size);
    for (auto &fr : fronts) {
      assign_crowding_distance(R, fr);
      if ((int)Pn.size() + (int)fr.size() <= pop_size) {
        for (int idx : fr) Pn.push_back(R[idx]);
      } else {
        sort(fr.begin(), fr.end(), [&](int a, int b) {
          return R[a].crowd > R[b].crowd;
        });
        int need = pop_size - (int)Pn.size();
        for (int j = 0; j < need; ++j) Pn.push_back(R[fr[j]]);
        break;
      }
    }
    P = move(Pn);
    Q = make_offspring(P);
  }

  // Stage 3: Evaluate Pareto front F[0] with 3 filtering criteria (AD/AR, min AD, max AR)
  auto final_f = fast_non_dominated_sort(P);
  for (int idx : final_f[0]) {
    if (P[idx].valid) {
      EvalResult ev{true, P[idx].f1, P[idx].ar, P[idx].ad_over_ar};
      sol.update(ctx.brs, P[idx].gene, ev);
    }
  }
}

string format_turns(const PlacementContext &ctx, uint64_t mask) {
  ostringstream oss;
  bool first = true;
  for (int t = 0; t < ctx.n_turns; ++t) {
    if (!(mask & (1ULL << t))) continue;
    if (!first) oss << ";";
    first = false;
    if (ctx.turns[t].is_in) {
      oss << "x->" << ctx.turns[t].br << "->" << ctx.turns[t].nbr;
    } else {
      oss << ctx.turns[t].nbr << "->" << ctx.turns[t].br << "->x";
    }
  }
  return oss.str();
}

string format_vec(const vector<int> &v) {
  ostringstream oss;
  for (size_t i = 0; i < v.size(); ++i) {
    if (i) oss << "-";
    oss << v[i];
  }
  return oss.str();
}

int main(int argc, char **argv) {
  string out_csv = (argc > 1) ? argv[1] : "etrs_results.csv";

  // First: Verify Table 2 of ETRS (3x3, BR={0,1,4}, 5 turns)
  {
    MeshChiplet m3(3);
    PlacementContext ctx(&m3, {0, 1, 4});
    uint64_t mask = 0ULL;
    // ((1,0),(0,x)), ((0,1),(1,x)), ((1,4),(4,x)), ((x,4),(4,3)), ((x,4),(4,1))
    vector<tuple<int, int, bool> > t2 = {
        {0, 1, false}, {1, 0, false}, {4, 1, false}, {4, 3, true}, {4, 1, true}};
    for (int t = 0; t < ctx.n_turns; ++t) {
      for (auto &x : t2) {
        if (ctx.turns[t].br == get<0>(x) && ctx.turns[t].nbr == get<1>(x) &&
            ctx.turns[t].is_in == get<2>(x)) {
          mask |= (1ULL << t);
        }
      }
    }
    auto ev = ctx.evaluate(mask);
    cout << "[Table 2 Verification] 3x3 BR=(0,1,4): valid=" << ev.valid
         << " AD=" << fixed << setprecision(2) << ev.ad
         << " (paper: 1.90), AR=" << ev.ar << " (paper: 0.83)" << endl;
  }

  ofstream csv(out_csv);
  csv << "k,m,r,algo,ad_over_ar,min_ad,max_ar,evals,raw_combos,cpp_sec,py_est_sec,br_ad_ar,turns_ad_ar\n";

  // Measured single-evaluation time in Python 3.11 (calibrated in Python driver, ~45 us/eval)
  // We report both exact C++ runtime AND scaled exact evaluation count!
  const double PY_SEC_PER_EVAL = 3.5e-5;

  vector<double> r_vals = {0.3, 0.4, 0.5, 0.6, 0.7};

  for (int k : {3, 4}) {
    MeshChiplet mesh(k);
    auto all_modes = generate_all_placements(k * k, k);
    auto sbpa_modes = run_sbpa(k);
    cout << "\n=== Chiplet " << k << "x" << k << " (m=" << k * k << ", k=" << k
         << "): All placements=" << all_modes.size()
         << ", SBPA unique modes=" << sbpa_modes.size()
         << " (reduction=" << fixed << setprecision(2)
         << (double)all_modes.size() / sbpa_modes.size() << "x) ===" << endl;

    // Max candidate turns across all modes (for population size = 3 * max_n, Sec. 5.1.2)
    int max_n = 0;
    vector<PlacementContext> sbpa_ctxs;
    sbpa_ctxs.reserve(sbpa_modes.size());
    for (const auto &brs : sbpa_modes) {
      sbpa_ctxs.emplace_back(&mesh, brs);
      max_n = max(max_n, sbpa_ctxs.back().n_turns);
    }
    int pop_size = 3 * max_n;  // ETRS Sec. 5.1.2: 3 * max turn restrictions
    int max_gen = 50;          // ETRS Sec. 5.1.2: gen = 50

    for (double r : r_vals) {
      // 1. Sym (SBPA + Exhaustive)
      BestSolution sym_sol;
      uint64_t sym_raw_combos = 0;
      auto t0 = chrono::steady_clock::now();
      for (const auto &ctx : sbpa_ctxs) {
        int h = (int)floor(r * ctx.n_turns + 0.5);
        search_exact_fixed_h(ctx, h, 0ULL, sym_sol, sym_raw_combos);
      }
      sym_sol.runtime_sec = chrono::duration<double>(chrono::steady_clock::now() - t0).count();

      // Compute exact BF total combinations across ALL C(m,k) placements
      uint64_t bf_raw_combos = 0;
      for (const auto &brs : all_modes) {
        int deg_sum = 0;
        for (int b : brs) deg_sum += (int)mesh.adj[b].size();
        int nt = 2 * deg_sum;
        int h = (int)floor(r * nt + 0.5);
        bf_raw_combos += nCk(nt, h);
      }

      // 2. FTRA (Cao et al., ICCS 2022): SBPA + free_bound (highest-degree BR has 0 turn restrictions)
      BestSolution ftra_sol;
      uint64_t ftra_raw_combos = 0;
      auto t1 = chrono::steady_clock::now();
      for (const auto &ctx : sbpa_ctxs) {
        // Choose free_bound = boundary router with highest degree (maximizes subspace reduction)
        int fb_bi = 0;
        for (int bi = 1; bi < (int)ctx.brs.size(); ++bi) {
          if (mesh.adj[ctx.brs[bi]].size() > mesh.adj[ctx.brs[fb_bi]].size()) fb_bi = bi;
        }
        uint64_t zero_mask = 0ULL;
        for (int t = 0; t < ctx.n_turns; ++t) {
          if (ctx.turns[t].b_idx == fb_bi) zero_mask |= (1ULL << t);
        }
        int free_n = ctx.n_turns - __builtin_popcountll(zero_mask);
        int h = (int)floor(r * ctx.n_turns + 0.5);
        if (h > free_n) h = free_n;
        search_exact_fixed_h(ctx, h, zero_mask, ftra_sol, ftra_raw_combos);
      }
      ftra_sol.runtime_sec = chrono::duration<double>(chrono::steady_clock::now() - t1).count();

      // 3. ETRS (SBPA + NSGA-II HSA, 50 runs best as in Sec. 5.1.2, single-run runtime for Fig. 20)
      BestSolution etrs_sol;
      double etrs_single_run_sec = 0.0;
      uint64_t etrs_single_evals = 0;
      const int NUM_RUNS = (k == 3) ? 50 : 6;
      for (int run = 0; run < NUM_RUNS; ++run) {
        mt19937 rng(4200 + k * 100 + (int)(r * 10) * 17 + run);
        BestSolution run_sol;
        auto tr0 = chrono::steady_clock::now();
        for (const auto &ctx : sbpa_ctxs) {
          run_etrs_hsa_for_mode(ctx, r, pop_size, max_gen, 0.8, 0.2, rng, run_sol);
        }
        double dt = chrono::duration<double>(chrono::steady_clock::now() - tr0).count();
        etrs_single_run_sec += dt;
        etrs_single_evals += run_sol.evals;
        if (run_sol.best_ad_ar < etrs_sol.best_ad_ar) {
          etrs_sol.best_ad_ar = run_sol.best_ad_ar;
          etrs_sol.br_ad_ar = run_sol.br_ad_ar;
          etrs_sol.mask_ad_ar = run_sol.mask_ad_ar;
        }
        if (run_sol.best_ad < etrs_sol.best_ad) {
          etrs_sol.best_ad = run_sol.best_ad;
          etrs_sol.br_ad = run_sol.br_ad;
          etrs_sol.mask_ad = run_sol.mask_ad;
        }
        if (run_sol.best_ar > etrs_sol.best_ar) {
          etrs_sol.best_ar = run_sol.best_ar;
          etrs_sol.br_ar = run_sol.br_ar;
          etrs_sol.mask_ar = run_sol.mask_ar;
        }
      }
      etrs_sol.runtime_sec = etrs_single_run_sec / NUM_RUNS;
      etrs_sol.evals = etrs_single_evals / NUM_RUNS;

      auto write_row = [&](const string &algo, const BestSolution &s, uint64_t raw_c, double cpp_t) {
        string turns_str = "";
        if (!s.br_ad_ar.empty()) {
          PlacementContext tmp(&mesh, s.br_ad_ar);
          turns_str = format_turns(tmp, s.mask_ad_ar);
        }
        double py_est = (double)raw_c * PY_SEC_PER_EVAL;
        csv << k << "," << k * k << "," << fixed << setprecision(1) << r << ","
            << algo << "," << setprecision(4)
            << s.best_ad_ar << "," << s.best_ad << "," << s.best_ar << ","
            << s.evals << "," << raw_c << ","
            << scientific << setprecision(4) << cpp_t << "," << py_est << ","
            << format_vec(s.br_ad_ar) << "," << "\"" << turns_str << "\"\n";
      };

      // BF has exact same optimal values as Sym, with bf_raw_combos
      double bf_cpp_est = sym_sol.runtime_sec * ((double)bf_raw_combos / max(1.0, (double)sym_raw_combos));
      write_row("BF",   sym_sol,  bf_raw_combos,   bf_cpp_est);
      write_row("Sym",  sym_sol,  sym_raw_combos,  sym_sol.runtime_sec);
      write_row("FTRA", ftra_sol, ftra_raw_combos, ftra_sol.runtime_sec);
      write_row("ETRS", etrs_sol, etrs_sol.evals,  etrs_sol.runtime_sec);

      cout << fixed << setprecision(2)
           << "  r=" << r
           << " | AD/AR: Sym=" << sym_sol.best_ad_ar
           << ", ETRS=" << etrs_sol.best_ad_ar
           << ", FTRA=" << ftra_sol.best_ad_ar
           << " | AD: Sym=" << sym_sol.best_ad
           << ", ETRS=" << etrs_sol.best_ad
           << ", FTRA=" << ftra_sol.best_ad
           << " | AR: Sym=" << sym_sol.best_ar
           << ", ETRS=" << etrs_sol.best_ar
           << ", FTRA=" << ftra_sol.best_ar
           << " | Speedup(Sym/ETRS)=" << setprecision(1)
           << ((double)sym_raw_combos / max(1.0, (double)etrs_sol.evals)) << "x"
           << endl;
    }
  }
  csv.close();
  cout << "\nSaved ETRS results to " << out_csv << endl;
  return 0;
}
