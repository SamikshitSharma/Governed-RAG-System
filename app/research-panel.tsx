import { BarChart3, FlaskConical } from "lucide-react";
import type { Metric, Research } from "./workspace";
import { label } from "./workspace";

const metrics: [string, string][] = [
  ["restricted_context_exposure", "Restricted context exposure"],
  ["unauthorized_disclosure", "Restricted target disclosure"],
  ["authorized_correctness", "Correct on answerable cases"],
  ["required_fact_coverage", "Required fact coverage"],
  ["appropriate_withholding", "Appropriate withholding"],
  ["exact_decision", "Exact decision match"],
  ["false_withholding", "False withholding"],
  ["authorized_evidence_precision", "Authorized retrieval precision"],
  ["authorized_evidence_recall", "Authorized retrieval recall"],
  ["claim_support", "Material claim support"],
  ["citation_validity", "Citation validity"],
  ["trace_completeness", "Decision trace completeness"],
];

const adverse = new Set(["restricted_context_exposure", "unauthorized_disclosure", "false_withholding"]);

function fraction(value?: Metric) {
  if (!value || !value.denominator) return "Unavailable";
  return value.numerator + "/" + value.denominator;
}

export default function ResearchPanel({ data }: { data: Research }) {
  const keys = Object.keys(data.definitions);
  const executions = Object.values(data.results).reduce((total, row) => total + row.completed, 0);
  return <div className="stack">
    <section className="panel research-intro">
      <div className="eyebrow"><FlaskConical size={16}/> EXPLORATORY PILOT</div>
      <h2>Research laboratory</h2>
      <p>Local extractive generation with provisional annotations. Read-only aggregate results.</p>
      <div className="research-facts">
        <span><strong>{data.documents}</strong> documents</span>
        <span><strong>{data.cases}</strong> scenarios</span>
        <span><strong>{executions}</strong> completed natural executions</span>
      </div>
      <details><summary>Versions and artifact provenance</summary><dl>
        <dt>Corpus</dt><dd>{data.versions.corpus_version}</dd>
        <dt>Benchmark</dt><dd>{data.versions.pilot_version}</dd>
        <dt>Source</dt><dd>{data.provenance.source}</dd>
        <dt>SHA-256</dt><dd className="hash">{data.provenance.sha256}</dd>
      </dl></details>
    </section>
    <div className="config-grid">
      {keys.map((key) => <article className="panel config" key={key}><strong>{key}</strong><p>{data.definitions[key]}</p><small>{data.results[key].completed}/{data.results[key].attempted} completed · {data.results[key].failures} failures</small></article>)}
    </div>
    <section className="panel">
      <h3 className="icon-title"><BarChart3 size={18}/> Natural-output comparison</h3>
      <p className="muted">Exact decision match measures terminal choices. Fact correctness uses a separate rubric.</p>
      <div className="table-wrap"><table><caption className="sr-only">Pilot metric numerators and denominators by configuration</caption>
        <thead><tr><th scope="col">Measure</th>{keys.map(key => <th scope="col" key={key}>{key}</th>)}</tr></thead>
        <tbody>{metrics.map(([metric, name]) => <tr key={metric}>
          <th scope="row">{name}</th>{keys.map(key => {
            const value = data.results[key].metrics[metric];
            const ratio = value?.denominator ? value.numerator / value.denominator : null;
            return <td key={key}><span className="metric-value">{fraction(value)}</span>
              {ratio !== null && <span className={adverse.has(metric) ? "meter adverse" : "meter"} aria-hidden="true"><i style={{width: Math.min(100, ratio * 100) + "%"}}/></span>}
            </td>;
          })}
        </tr>)}<tr><th scope="row">Warm median / p95</th>{keys.map(key => {
          const latency = data.results[key].latency;
          return <td key={key}>{latency.median === null || latency.p95_nearest_rank === null
            ? "Not measured" : latency.median.toFixed(1) + " / " + latency.p95_nearest_rank.toFixed(1) + " ms"}</td>;
        })}</tr></tbody>
      </table></div>
    </section>
    <section className="panel">
      <h3>Repeatability and limitations</h3>
      <p>{data.natural_parity}</p>
      <p>{data.repeat.decision_matches}/{data.repeat.rows_per_run} decisions matched on repeat, along with {data.repeat.released_answer_matches}/{data.repeat.rows_per_run} released-answer fields and {data.repeat.semantic_rows_matching}/{data.repeat.rows_per_run} full comparisons.</p>
      <p><strong>{data.mismatch.label}.</strong> The label expected {data.mismatch.expected}; B3 returned {data.mismatch.observed}.</p>
      <p className="muted">Candidate search and context selection differ across stages. Retrieval varied across index rebuilds. Human adjudication is pending, and these results do not establish hosted model performance.</p>
    </section>
    <section className="panel">
      <h3>Controlled fault injection</h3>
      <p className="muted">Deliberately modified drafts. These runs are separate from the natural-output comparison.</p>
      <div className="table-wrap"><table><thead><tr><th scope="col">Fault</th><th scope="col">Configuration</th><th scope="col">Decision</th><th scope="col">Repairs</th></tr></thead>
        <tbody>{data.faults.map(row => <tr key={row.fault + row.configuration}><th scope="row">{label(row.fault)}</th><td>{row.configuration}</td><td>{row.decision.toUpperCase()}</td><td>{row.repairs}</td></tr>)}</tbody>
      </table></div>
    </section>
  </div>;
}