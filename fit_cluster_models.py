"""Fast cluster-bootstrap logistic models on environment-level aggregates."""
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit

ROOT = Path(__file__).parent
OUT = ROOT / "artifacts" / "cluster_models"
OUT.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(20261026)

def design(df):
    x = pd.DataFrame({
        "intercept": 1.0,
        "log2N": np.log2(df["N"].astype(float)),
        "M16": (df["memory"] == "M16").astype(float),
        "MM": (df["memory"] == "MM").astype(float),
        "trap": df.get("trap_fraction", pd.Series(0.0, index=df.index)).astype(float),
        "blocks": (df.get("style", pd.Series("bernoulli", index=df.index)) == "blocks").astype(float),
    })
    if x["M16"].nunique() > 1:
        x["log2N_x_M16"] = x.log2N * x.M16
    if x["trap"].nunique() > 1:
        x["log2N_x_trap"] = x.log2N * x.trap
    # Remove constant non-intercept columns; they are not identifiable in a
    # fixed-effect model for the selected paired campaign.
    keep = [c for c in x.columns if c == "intercept" or x[c].nunique() > 1]
    x = x[keep]
    return x

def fit_binomial(x, successes, totals):
    X = x.to_numpy(float)
    successes = np.asarray(successes, dtype=float)
    totals = np.asarray(totals, dtype=float)
    def loss(beta):
        eta = X @ beta
        return float(np.sum(totals * np.logaddexp(0.0, eta) - successes * eta))
    def grad(beta):
        eta = X @ beta
        return X.T @ (totals * expit(eta) - successes)
    result = minimize(loss, np.zeros(X.shape[1]), jac=grad, method="L-BFGS-B",
                      options={"maxiter": 500, "ftol": 1e-9})
    return result.x

def fit_cluster(df, outcome, name, n_boot=500):
    df = df.copy()
    df["cluster"] = (df.get("style", pd.Series("bernoulli", index=df.index)).astype(str) + "_" +
                      df.get("trap_fraction", pd.Series(0, index=df.index)).astype(str) + "_" +
                      df["N"].astype(str) + "_" + df["memory"].astype(str) + "_" +
                      df["env_rep"].astype(str))
    group_keys = ["cluster", "style", "trap_fraction", "N", "memory"]
    y = df.groupby(group_keys)[outcome].mean().reset_index(name="mean_y")
    y["successes"] = y.mean_y * 4.0
    y["totals"] = 4.0
    Xdf = design(y)
    base = fit_binomial(Xdf, y.successes, y.totals)
    boot = []
    for _ in range(n_boot):
        idx = rng.integers(0, len(y), size=len(y))
        boot.append(fit_binomial(Xdf.iloc[idx], y.successes.iloc[idx], y.totals.iloc[idx]))
    boot = np.asarray(boot)
    rows = []
    for j, term in enumerate(Xdf.columns):
        lo, hi = np.quantile(boot[:, j], [.025, .975])
        rows.append({"model": name, "term": term, "coef": base[j],
                     "odds_ratio": np.exp(base[j]), "ci_low": lo, "ci_high": hi,
                     "odds_ratio_ci_low": np.exp(lo), "odds_ratio_ci_high": np.exp(hi),
                     "n_environment_clusters": len(y), "n_boot": n_boot})
    return pd.DataFrame(rows)

a = pd.read_csv(ROOT / "artifacts" / "paper_A_paired" / "raw_A_paired.csv")
b = pd.read_csv(ROOT / "artifacts" / "paper_B_paired" / "raw_B_paired.csv")
a_result = fit_cluster(a, "at_least_one", "A_success")
b_result = fit_cluster(b, "extinct", "B_extinction")
result = pd.concat([a_result, b_result], ignore_index=True)
result.to_csv(OUT / "cluster_bootstrap_logit.csv", index=False)
lines = ["# 环境簇 bootstrap 逻辑模型", "",
         "模型先在每个环境内聚合 4 个个体随机重复，再对环境簇进行 bootstrap。A线因变量为至少一个个体成功，B线因变量为灭绝。", "",
         "| 模型 | 项 | OR | 95%区间 | 环境簇数 |", "|---|---|---:|---:|---:|"]
for _, r in result.iterrows():
    lines.append(f"| {r.model} | {r.term} | {r.odds_ratio:.3f} | {np.exp(r.ci_low):.3f}–{np.exp(r.ci_high):.3f} | {int(r.n_environment_clusters)} |")
lines += ["", "模型用途：用交互项判断增加 N 的收益是否随记忆或陷阱强度改变；用环境簇 bootstrap 避免把同一环境内的重复误当成独立样本。", "", "文件：cluster_bootstrap_logit.csv。"]
(OUT / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(OUT / "REPORT.md")
