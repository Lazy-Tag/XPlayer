#ifndef XQC_SMDP_MEMO_H
#define XQC_SMDP_MEMO_H

#include "xqc_smdp_state.h"

#include <math.h>

typedef struct xqc_value_s {
    double Q;
    double D;
    double W;
    double T;
    double U;
    double score;
    double objective;
} xqc_value_t;

static inline double
xqc_value_utility(double Q, double D, double W)
{
#if XQC_SMDP_ENABLE_QOE_ONLY_REWARD
    (void)D;
    (void)W;
    return Q;
#else
    double wr = (D > XQC_EPS) ? (W / (D + XQC_EPS)) : 0.0;
    if (wr < 0.0) wr = 0.0;
    if (wr > 1.0) wr = 1.0;

    return (Q >= 0.0) ? Q * (1.0 - wr) : Q * (1.0 + wr);
#endif
}

static inline double
xqc_value_reward(double Q, double D, double W, double T)
{
    double reward = xqc_value_utility(Q, D, W);
#if XQC_SMDP_ENABLE_QOE_ONLY_REWARD
    (void)T;
#elif XQC_SMDP_ENABLE_TIME_NORMALIZED_SCORE
    if (T > XQC_EPS && isfinite(T)) {
        reward /= T;
    }
#else
    (void)T;
#endif
    return reward;
}

static inline xqc_value_t
xqc_value_make_full(double Q, double D, double W, double T,
                    double U, double lambda)
{
    xqc_value_t v;
    v.Q = Q; v.D = D; v.W = W; v.T = T; v.U = U;
    (void)lambda;
    v.score = U;
    v.objective = U;
    return v;
}

static inline xqc_value_t
xqc_value_make_with_lambda(double Q, double D, double W, double T,
                           double lambda)
{
    return xqc_value_make_full(Q, D, W, T, xqc_value_reward(Q, D, W, T),
                               lambda);
}

static inline xqc_value_t
xqc_value_make_with_time(double Q, double D, double W, double T)
{
    return xqc_value_make_with_lambda(Q, D, W, T, 0.0);
}

static inline xqc_value_t
xqc_value_make(double Q, double D, double W)
{
    return xqc_value_make_with_time(Q, D, W, 0.0);
}

static inline xqc_value_t
xqc_value_zero(double lambda)
{
    return xqc_value_make_with_lambda(0.0, 0.0, 0.0, 0.0, lambda);
}

static inline xqc_value_t
xqc_value_add_stats(const xqc_value_t *prefix,
                    double Q,
                    double D,
                    double W,
                    double T,
                    double lambda)
{
    xqc_value_t p = prefix ? *prefix : xqc_value_zero(lambda);
#if XQC_SMDP_ENABLE_STEPWISE_REWARD_ACCUMULATION
    double U = p.U + xqc_value_reward(Q, D, W, T);
    return xqc_value_make_full(p.Q + Q, p.D + D, p.W + W,
                               p.T + T, U, lambda);
#else
    return xqc_value_make_with_lambda(p.Q + Q, p.D + D, p.W + W,
                                      p.T + T, lambda);
#endif
}

static inline xqc_value_t
xqc_value_sum(const xqc_value_t *a, const xqc_value_t *b, double lambda)
{
    xqc_value_t va = a ? *a : xqc_value_zero(lambda);
    xqc_value_t vb = b ? *b : xqc_value_zero(lambda);
    double Q = va.Q + vb.Q;
    double D = va.D + vb.D;
    double W = va.W + vb.W;
    double T = va.T + vb.T;
#if XQC_SMDP_ENABLE_STEPWISE_REWARD_ACCUMULATION
    return xqc_value_make_full(Q, D, W, T, va.U + vb.U, lambda);
#else
    return xqc_value_make_with_lambda(Q, D, W, T, lambda);
#endif
}

/* Combine two mutually exclusive child subtrees by transition probability.
 * Stepwise mode propagates their accumulated rewards. Aggregate mode first
 * propagates Q/D/W/T (including T), then derives this node's reward. */
static inline xqc_value_t
xqc_value_mix_expected(double weight_a, const xqc_value_t *a,
                       double weight_b, const xqc_value_t *b,
                       double lambda)
{
    xqc_value_t va = a ? *a : xqc_value_zero(lambda);
    xqc_value_t vb = b ? *b : xqc_value_zero(lambda);
    double Q = weight_a * va.Q + weight_b * vb.Q;
    double D = weight_a * va.D + weight_b * vb.D;
    double W = weight_a * va.W + weight_b * vb.W;
    double T = weight_a * va.T + weight_b * vb.T;
#if XQC_SMDP_ENABLE_STEPWISE_REWARD_ACCUMULATION
    double U = weight_a * va.U + weight_b * vb.U;
    return xqc_value_make_full(Q, D, W, T, U, lambda);
#else
    return xqc_value_make_with_lambda(Q, D, W, T, lambda);
#endif
}

#if XQC_SMDP_ENABLE_MEMO
int  xqc_memo_get(const xqc_smdp_state_t *s, int horizon, int depth, double B,
                  double lambda,
                  const double anchor_B[XQC_FIXED_K],
                  xqc_value_t *out_v, double out_bestB[XQC_FIXED_K]);

void xqc_memo_put(const xqc_smdp_state_t *s, int horizon, int depth, double B,
                  double lambda,
                  const double anchor_B[XQC_FIXED_K],
                  xqc_value_t v, const double bestB[XQC_FIXED_K]);
#endif

#endif /* XQC_SMDP_MEMO_H */
