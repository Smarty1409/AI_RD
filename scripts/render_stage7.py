"""Render a standalone FRIDAY research report from the audited Stage 7 tables."""

import csv
import json
import sys
from pathlib import Path


def report_data(folder):
    def table(name):
        with (folder / name).open() as file:
            return list(csv.DictReader(file))

    def numbers(row):
        return [float(f"{float(row[k]):.9g}") for k in ("mean", "median", "sd", "lo95", "hi95")]

    cases = {}
    for row in table("statistics.csv"):
        case = cases.setdefault(row["law"], {}).setdefault(row["level"], {}).setdefault(row["n"], {})
        model = case.setdefault("models", {}).setdefault(row["model"], {"p": int(row["parameters"])})
        model[row["metric"]] = numbers(row)
    for row in table("paired.csv"):
        case = cases[row["law"]][row["level"]][row["n"]]
        case[row["regime"]] = numbers(row) + [int(row["neural_wins"]), int(row["count"])]
    for row in table("decisions.csv"):
        case = cases[row["law"]][row["level"]][row["n"]]
        model = case["models"][row["choice"]]
        if row["regime"] == "test":
            model[row["policy"]] = 1 + model.get(row["policy"], 0)
    return cases


PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>FRIDAY · NN-001 comparative study</title>
<style>
*{box-sizing:border-box}body{background:#f3f6f5;color:#152d39;margin:0;font:16px/1.5 -apple-system,BlinkMacSystemFont,sans-serif}
main{max-width:1120px;margin:auto;padding:38px 22px 56px}
header{display:flex;justify-content:space-between;align-items:baseline;border-bottom:2px solid #183645;padding-bottom:14px}
strong{letter-spacing:.14em;font-size:21px}small,label,th{font-size:13px;color:#415e6b}
h1{font-size:clamp(27px,4vw,40px);letter-spacing:-.035em;margin:28px 0 4px}h2{font-size:21px;letter-spacing:-.02em;margin:26px 0 6px}p{margin:3px 0 15px}
form{display:flex;gap:10px;flex-wrap:wrap;margin:22px 0}
label{flex:1 1 145px;font-weight:600}select{margin-top:4px;background:white;display:block;width:100%;border:1px solid #adc0c5;border-radius:5px;color:inherit;font-family:inherit;padding:10px 8px;font-size:15px}
section{border:1px solid #dbe4e4;background:white;padding:5px 22px 20px;border-radius:10px}
.scroll{overflow:auto}table{min-width:750px;width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
td,th{text-align:right;padding:11px 7px;border-bottom:1px solid #e0e8eb;white-space:nowrap}
td:first-child,th:first-child{text-align:left}tr.nn{background:#e5f5f1;color:#005f57;font-weight:600}
.track{position:relative;width:25%}.track div{height:8px;background:#87a4b6;border-radius:1px}.nn .track div{background:#007568}
.track b{position:absolute;top:calc(50% - 1px);height:2px;background:#192f40}.track b:before,.track b:after{content:"";border-left:2px solid;position:absolute;top:-4px;height:10px}.track b:before{left:0}.track b:after{right:0}
td.track{padding:0}.note{border-left:4px solid #007568;padding:8px 14px;background:#eff8f6;margin-top:19px}
footer{color:#435e6a;font-size:14px;margin-top:20px}#compare{font-variant-numeric:tabular-nums}#compare span{color:#007568;font-weight:700}
</style>
<main>
<header><strong>FRIDAY</strong><small>AI_RD &nbsp; / &nbsp; NN-001 &nbsp; / &nbsp; Stage 7</small></header>
<h1>Which model predicts best?</h1>
<p>Independent synthetic datasets · 12 replications per condition · fixed neural initialization</p>
<form id="filters">
<label>Relationship<select id="law"></select></label>
<label>Observations<select id="size"><option>100</option><option selected>1000</option><option>10000</option></select></label>
<label>Noise<select id="noise"></select></label>
<label>Evaluation<select id="regime"><option value="test">Interpolation</option><option value="extrapolation">Extrapolation</option></select></label>
</form>
<section>
<h2>Prediction error</h2>
<p><small>Shorter bars indicate less error. Black lines show pointwise 95% bootstrap intervals for mean RMSE. Scale resets per view.</small></p>
<div class="scroll"><table><thead><tr><th>Model</th><th></th><th>Mean RMSE</th><th>95% interval</th><th>Median</th><th>Sample SD</th></tr></thead><tbody id="chart"></tbody></table></div>
<div id="compare" class="note" aria-live="polite"></div>
<h2>Accuracy and fitting cost</h2>
<p><small>Means across the same 12 datasets. Gap = assessment RMSE − training RMSE. Negative R² means worse than predicting the assessment set mean.</small></p>
<div class="scroll"><table><thead><tr><th>Model</th><th>MAE</th><th>R²</th><th>Train RMSE</th><th>Val. RMSE</th><th>Gap</th><th>Parameters</th><th>Fit (ms)</th></tr></thead><tbody id="scores"></tbody></table></div>
<h2>Selections before test scoring</h2>
<p><small>Number of selections out of 12. The economy rule favors closed-form fits within 2% of minimum validation RMSE, then fewer parameters within a further 1% of the best closed-form fit, still inside the original band.</small></p>
<div class="scroll"><table><thead><tr><th>Model</th><th>Validation minimum</th><th>Economy</th><th>Baselines only</th></tr></thead><tbody id="choices"></tbody></table></div>
</section>
<footer>70% training · 15% validation · 15% independent interpolation. Additional extrapolation points cover the next quarter-span on the right.
Standard deviations of additive Gaussian noise for linear, quadratic, square root, sine, cubic and exponential are 0.20, 0.03, 0.05, 0.07, 0.30 and 1.40. High noise triples each value.
Square-root regression is excluded on negative domains. Error units differ across relationships. Uncertainty reflects dataset variation only. These are exploratory comparisons without a multiple-testing adjustment.</footer>
</main>
<script>
const cases=__DATA__, el=id=>document.getElementById(id);
const names={linear:"Linear",quadratic:"Quadratic",sqrt:"Square root",sine:"Sine",cubic:"Cubic",exp:"Exponential",noise:"Pure noise",shuffled:"Shuffled sine","square-root":"Square root",NN001:"NN-001",mean:"Mean"};
const fmt=x=>x!==0 && Math.abs(x)<0.0001?x.toExponential(2):Number(x.toPrecision(4)).toString();
for(const law of Object.keys(cases)) el("law").add(new Option(names[law],law));
el("law").value="sine";
function levels(){
 const law=el("law").value,old=el("noise").value;
 el("noise").replaceChildren();
 for(const level of Object.keys(cases[law])){
   let title=law==="noise"?"Gaussian":law==="shuffled"?"Permuted":{0:"Clean",1:"Standard",3:"High"}[level];
   el("noise").add(new Option(title,level));
 }
 if(cases[law][old]) el("noise").value=old;
}
function render(){
 const r=el("regime").value,c=cases[el("law").value][el("noise").value][el("size").value];
 const models=Object.entries(c.models),hi=Math.max(...models.map(([k,m])=>m[r+"_rmse"][4]))*1.02;
 let chart="",scores="",choices="";
 for(const [k,m] of models){
   const [mean,med,sd,lo,up]=m[r+"_rmse"];
   const start='<tr class="'+(k==="NN001"?"nn":"")+'"><td>'+names[k]+'</td>';
   const cells=values=>values.map(v=>"<td>"+v+"</td>").join("")+"</tr>";
   chart+=start+'<td class="track"><div style="width:'+100*mean/hi+'%"></div><b style="left:'+100*lo/hi+'%;width:'+100*(up-lo)/hi+'%"></b></td>'+cells([fmt(mean),fmt(lo)+" – "+fmt(up),fmt(med),fmt(sd)]);
   scores+=start+cells([m[r+"_mae"][0],m[r+"_r2"][0],m.train_rmse[0],m.validation_rmse[0],m[r+"_gap"][0],m.p,m.fit_seconds[0]*1000].map(fmt));
   choices+=start+cells([m.validation||0,m.economy||0,m.simple||0]);
 }
 el("chart").innerHTML=chart;el("scores").innerHTML=scores;el("choices").innerHTML=choices;
 const [d,,,low,high,wins,total]=c[r];
 el("compare").innerHTML="<span>"+wins+" of "+total+"</span> datasets had lower NN-001 RMSE than the baseline chosen on validation data. Mean paired difference (baseline minus NN-001) = "+fmt(d)+" [95% interval "+fmt(low)+", "+fmt(high)+"]. Positive favors NN-001.";
}
el("law").onchange=levels;el("filters").onchange=render;levels();render();
</script></html>
"""

if __name__ == "__main__":
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("artifacts/friday-stage7")
    payload = json.dumps(report_data(folder), separators=(",", ":"), allow_nan=False)
    with (folder / "report.html").open("x") as out:
        out.write(PAGE.replace("__DATA__", payload.replace("<", "\\u003c")))
