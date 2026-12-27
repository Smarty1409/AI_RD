"""Independent FRIDAY Stage 7 audit. Uses NumPy and the files, no AI_RD imports."""

import csv
import hashlib
import json
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np


# This list and the seed construction independently encode the frozen design.
LAWS = {
    "linear": (0, 4, lambda x: 1 + x*2, 0.20),
    "quadratic": (-1, 1, lambda x: x*x, 0.03),
    "sqrt": (0, 4, np.sqrt, 0.05),
    "sine": (0, 2*np.pi, np.sin, 0.07),
    "cubic": (-2, 2, lambda x: x*x*x, 0.30),
    "exp": (0, 4, np.exp, 1.40),
    "noise": (0, 2*np.pi, None, 1.0),
    "shuffled": (0, 2*np.pi, np.sin, 0.0),
}


def check(value, expected):
    if not math.isclose(float(value), float(expected), abs_tol=1e-10, rel_tol=1e-10):
        raise AssertionError((value, expected))


def regenerate(law, n, level, seed, part):
    lo, hi, f, sigma = LAWS[law]
    size = n * (70 if part == 0 else 15) // 100
    streams = [np.random.default_rng(np.random.SeedSequence(
        [seed, n, part], spawn_key=(i,))) for i in range(3)]
    z = streams[0].random(size)
    if part == 0:
        z[:2] = 0, 1
    if part == 3:
        z = 1 + (1-z)/4
    x = lo + (hi-lo)*z
    if law == "shuffled":
        return x, streams[2].permutation(f(x))
    y = np.zeros(size) if law == "noise" else f(x)
    return x, y + level*sigma*streams[1].standard_normal(size)


def predict(name, state, x):
    if name == "mean":
        return np.full_like(x, state["mean"])
    if name == "NN001":
        w, sx, sy = state["weights"], state["x"], state["y"]
        a = ((x-sx["mean"]-sx["correction"])/sx["scale"])[:, None]
        for layer in (1, 2, 3):
            a = np.einsum("ij,jk->ik", a, np.asarray(w[f"w{layer}"])) + w[f"b{layer}"]
            if layer < 3:
                a = np.tanh(a)
        return a[:, 0]*sy["scale"] + sy["correction"] + sy["mean"]
    feature = np.sqrt(x) if name == "square-root" else x
    z = (feature-state["center"])/state["scale"]
    return (state["intercept"] + state["intercept_correction"]
            + z*state["slope"] + (z*z)*state["curvature"])


def choices(models, scale):
    eps = 1e-12*scale
    loss = {k: m["validation_rmse"] for k, m in models.items()}
    size = {k: m["parameters"] for k, m in models.items()}

    def choose(keys):
        threshold = min(loss[k] for k in keys) + eps
        return min((size[k], k) for k in keys if loss[k] <= threshold)[1]

    baseline = set(loss) - {"NN001"}
    selected = choose(loss)
    economical = selected
    limit = min(1.02*min(loss.values()), 1.01*min(loss[k] for k in baseline)) + eps
    affordable = [(size[k], loss[k], k) for k in baseline if loss[k] <= limit]
    if affordable:
        economical = min(affordable)[2]
    return {"validation": selected, "simple": choose(baseline), "economy": economical}


def verify(folder):
    def table(name):
        with (folder / f"{name}.csv").open() as inp:
            return list(csv.DictReader(inp))

    ledger = folder / "development.jsonl"
    assert hashlib.sha256(ledger.read_bytes()).hexdigest() == (folder / "frozen.sha256").read_text()
    models = table("models")
    decisions = table("decisions")
    assert len(models) == 3384 and len(decisions) == 4320
    assert json.loads((folder / "failures.json").read_text()) == []
    seen = set()
    it, decision_it = iter(models), iter(decisions)
    stats, pairs, policies = defaultdict(list), defaultdict(list), defaultdict(lambda: defaultdict(list))
    for line in ledger.read_text().splitlines():
        run = json.loads(line)
        t, entries = run["trial"], run["models"]
        law, n, level, rep = (t[k] for k in ("law", "n", "level", "replicate"))
        assert n in (100, 1000, 10000) and rep in range(1, 13)
        assert level in ((0, 1, 3) if law not in ("shuffled", "noise") else (int(law == "noise"),))
        key = (law, n, level, rep)
        assert key not in seen
        seen.add(key)
        seed = 770000 + list(LAWS).index(law)*100 + rep
        assert run["data_seed"] == seed
        expected = {"mean": 1, "linear": 2, "quadratic": 3, "NN001": 321}
        if LAWS[law][0] >= 0:
            expected["square-root"] = 2
        assert expected == {k: v["parameters"] for k, v in entries.items()}
        assert not run["errors"]
        draws = [regenerate(*key[:3], seed, part) for part in range(4)]
        xs = np.concatenate([x for x, _ in draws])
        assert len(xs) == len(np.unique(xs))
        assert draws[0][0].min() < draws[2][0].min() < draws[2][0].max() < draws[0][0].max()
        assert draws[0][0].max() < draws[3][0].min()
        scale = draws[0][1].std()
        check(run["scale"], scale)
        assert choices(entries, scale) == run["choices"]
        for label, values in zip(("x", "y"), draws[0]):
            scaler = entries["NN001"]["state"][label]
            check(scaler["mean"], values.mean())
            check(scaler["scale"], values.std())
        fitted = {}
        for name, record in entries.items():
            row = next(it)
            assert row["model"] == name and all(str(v) == row[k] for k,v in t.items())
            assert int(row["parameters"]) == expected[name] and int(row["data_seed"]) == seed
            assert row["stop_reason"] == record.get("stop_reason", "closed_form")
            for field in ("epochs", "best_epoch"):
                assert row[field] == str(record.get(field, ""))
            assert float(row["fit_seconds"]) == record["fit_seconds"] > 0
            fitted[name] = row
            for prefix, (x, y) in zip(("train", "validation", "test", "extrapolation"), draws):
                residual = predict(name, record["state"], x) - y
                check(row[prefix+"_mae"], np.abs(residual).mean())
                check(row[prefix+"_rmse"], np.mean(residual**2)**0.5)
                check(row[prefix+"_r2"], 1 - np.mean(residual**2)/y.var())
                if prefix in ("train", "validation"):
                    for metric in ("mae", "rmse", "r2"):
                        field = f"{prefix}_{metric}"
                        check(row[field], record[field])
                if prefix != "train":
                    check(row[prefix+"_gap"], float(row[prefix+"_rmse"])-float(row["train_rmse"]))
                if prefix == "train" and name != "NN001":
                    # At an OLS optimum residuals are orthogonal to every fitted feature.
                    feature = np.sqrt(x) if name == "square-root" else x
                    for degree in range(expected[name]):
                        check(np.mean(residual*feature**degree), 0)
            for k, value in row.items():
                if k.endswith(("_mae","_rmse","_r2","_gap")) or k == "fit_seconds":
                    stats[(law,n,level,name,k)].append(float(value))
        for region in ("test","extrapolation"):
            loss = {name: float(r[region+"_rmse"]) for name, r in fitted.items()}
            minimum = min(loss.values())
            pairs[(law,n,level,region)].append(loss[run["choices"]["simple"]]-loss["NN001"])
            for policy, chosen in run["choices"].items():
                row = next(decision_it)
                assert (row["policy"],row["choice"],row["regime"]) == (policy,chosen,region)
                assert all(str(v) == row[k] for k,v in t.items())
                assert int(row["data_seed"]) == seed
                check(row["hindsight_rmse"],minimum)
                check(row["rmse"],loss[chosen])
                check(row["regret"],loss[chosen]-minimum)
                for k,v in dict(exact=loss[chosen]<=minimum+1e-12*scale,
                                within_2pct=loss[chosen]<=1.02*minimum+1e-12*scale,
                                normalized_regret=(loss[chosen]-minimum)/scale,
                                neural=chosen=="NN001",parameters=expected[chosen],
                                fit_seconds=entries[chosen]["fit_seconds"]).items():
                    check(row[k],v)
                    policies[region,policy,k][rep].append(float(v))
    assert len(seen)==720 and next(it,None) is None and next(decision_it,None) is None
    # Recreate the bootstrap using draw multiplicities and weighted sums.
    sampled = np.random.default_rng(907).integers(0,12,size=(10000,12))
    weights = np.stack([(sampled==i).sum(axis=1) for i in range(12)],axis=1)/12
    for table_name, values, fields in [
        ("statistics",stats,("law","n","level","model","metric")),
        ("paired",pairs,("law","n","level","regime")),
        ("policies",policies,("regime","policy","metric")),
    ]:
        records=table(table_name)
        assert len(records)==len(values)
        for r in records:
            index=tuple(int(r[k]) if k in ("n","level") else r[k] for k in fields)
            vector=values.pop(index)
            if table_name=="policies":
                assert int(r["trials"]) == 720 and int(r["blocks"]) == 12
                assert all(len(v) == 60 for v in vector.values())
                vector=[statistics.mean(v) for v in vector.values()]
            else:
                assert int(r["count"]) == 12
            if table_name=="statistics":
                assert int(r["parameters"]) == {"mean": 1, "linear": 2, "square-root": 2,
                                                 "quadratic": 3, "NN001": 321}[r["model"]]
            if table_name=="paired":
                check(r["neural_wins"],sum(v>0 for v in vector))
            assert len(vector)==12
            check(r["mean"],statistics.mean(vector))
            check(r["median"],statistics.median(vector))
            check(r["sd"],statistics.stdev(vector))
            bounds=np.percentile(weights @ np.array(vector), [2.5,97.5])
            check(r["lo95"],bounds[0])
            check(r["hi95"],bounds[1])
        print(table_name, len(records), "summary rows independently verified")
    print(len(seen), "datasets,", len(models), "fits,", len(decisions), "policy outcomes verified")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("audit requires assertions enabled")
    verify(Path(sys.argv[1]) if len(sys.argv)>1 else Path("artifacts/friday-stage7"))
