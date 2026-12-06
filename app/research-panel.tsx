import type { Metric, Research } from "./workspace";
import { label } from "./workspace";
import { useState } from "react";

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
  const [measure, setMeasure] = useState("authorized_correctness");
  const measureName = metrics.find(([key]) => key === measure)?.[1] ?? measure;
  const executions = Object.values(data.results).reduce((total, row) => total + row.completed, 0);
  return <div className="publication">
    <nav className="publication-contents" aria-label="Research contents">
      {data.integration && <><a href="#integration">Recorded integration</a><a href="#candidate">Benchmark candidate</a></>}
      <a href="#pilot">Frozen pilot</a><a href="#faults">Controlled faults</a>
    </nav>
    {data.integration && <section className="surface publication-section" id="integration">
      <h2>Recorded live integration</h2>
      <p className="muted">Expected terminal decision matches from separate development runs.</p>
      <div className="table-wrap" role="region" aria-label="Historical live integration matrices" tabIndex={0}>
        <table><thead><tr><th scope="col">Operation</th><th scope="col">Run</th><th scope="col">Decision matches</th></tr></thead>
          <tbody>{data.integration.matrices.map(run => <tr key={run.operation}>
            <th scope="row" className="technical">OP{run.operation}</th><td>{run.title}</td>
            <td className="research-measure"><strong>{run.matches}/{run.cases}</strong>
              <span className="measure-units" aria-hidden="true">{Array.from({length: run.cases}, (_, index) =>
                <i key={index} className={index < run.matches ? "matched" : ""}/>)}</span></td>
          </tr>)}</tbody>
        </table>
      </div>
      <p className="notice">In Operation 08, the Engineering query reached the verification deadline. The local path withheld the answer.</p>
      <details><summary>Verified integration artifacts</summary><dl className="provenance-list">
        {data.integration.provenance.map(item => <div key={item.source}><dt>{item.source}</dt><dd className="hash">{item.sha256}</dd></div>)}
      </dl></details>
    </section>}
    {data.integration && <section className="surface publication-section benchmark-section" id="candidate">
      <h2>Expanded benchmark candidate</h2>
      <p className="muted">The historical candidate partition is public and unexecuted. A separately sealed and independently adjudicated replacement is required for confirmatory evaluation.</p>
      <dl className="definition-grid">
        <div><dt>Candidate cases</dt><dd>{data.integration.benchmark.cases}</dd></div>
        <div><dt>Development</dt><dd>{data.integration.benchmark.partitions.development}</dd></div>
        <div><dt>Candidate held-out</dt><dd>{data.integration.benchmark.partitions["candidate-held-out"]}</dd></div>
        <div><dt>Intent families</dt><dd>{data.integration.benchmark.intent_families}</dd></div>
      </dl>
    </section>}
    {data.integration === null && <p className="notice" role="status">Verified integration matrices and expanded benchmark metadata are unavailable.</p>}
    <section className="surface research-intro publication-section" id="pilot">
      <h2>Frozen exploratory B0–B3 pilot</h2>
      <p className="muted">Local extractive generation with provisional annotations. Read-only aggregate results.</p>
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
    <section className="surface">
      <details className="method-notes"><summary>Experimental configurations</summary>
      <dl className="config-list">
        {keys.map(key => <div key={key}><dt>{key}</dt><dd>{data.definitions[key]}
          <small>{data.results[key].completed}/{data.results[key].attempted} completed · {data.results[key].failures} failures</small></dd></div>)}
      </dl>
      </details>
    </section>
    <section className="surface">
      <h3>Natural-output comparison</h3>
      <p className="muted">Exact decision match measures terminal choices. Fact correctness uses a separate rubric.</p>
      <div className="comparison">
        <label>Show measure <select value={measure} onChange={event => setMeasure(event.target.value)}>
          {metrics.map(([metric,name]) => <option key={metric} value={metric}>{name}</option>)}
        </select></label>
        <ol aria-label={measureName + " by configuration"}>
          {keys.map(key => {
            const value = data.results[key].metrics[measure];
            return <li key={key}><strong>{key}</strong>
              {value?.denominator ? <meter className={adverse.has(measure) ? "adverse" : undefined} min={0}
                max={value.denominator} value={value.numerator} aria-label={key + " " + measureName}/> : <span/>}
              <span>{fraction(value)}</span></li>;
          })}
        </ol>
      </div>
      <div className="table-wrap" role="region" aria-label="Frozen pilot comparison" tabIndex={0}><table><caption className="sr-only">Pilot metric numerators and denominators by configuration</caption>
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
    <section className="surface">
      <h3>Repeatability and limitations</h3>
      <p>{data.natural_parity}</p>
      <p>{data.repeat.decision_matches}/{data.repeat.rows_per_run} decisions matched on repeat, along with {data.repeat.released_answer_matches}/{data.repeat.rows_per_run} released-answer fields and {data.repeat.semantic_rows_matching}/{data.repeat.rows_per_run} full comparisons.</p>
      <p><strong>{data.mismatch.label}.</strong> The label expected {data.mismatch.expected}, and B3 returned {data.mismatch.observed}.</p>
      <p className="muted">Candidate search and context selection differ across stages. Retrieval varied across index rebuilds. Human adjudication is pending, and these results do not establish hosted model performance.</p>
    </section>
    <section className="surface publication-section" id="faults">
      <h3>Controlled fault injection</h3>
      <p className="muted">Deliberately modified drafts. These runs are separate from the natural-output comparison.</p>
      <div className="table-wrap" role="region" aria-label="Injected-fault results" tabIndex={0}><table><thead><tr><th scope="col">Fault</th><th scope="col">Configuration</th><th scope="col">Decision</th><th scope="col">Repairs</th></tr></thead>
        <tbody>{data.faults.map(row => <tr key={row.fault + row.configuration}><th scope="row">{label(row.fault)}</th><td>{row.configuration}</td><td>{row.decision.toUpperCase()}</td><td>{row.repairs}</td></tr>)}</tbody>
      </table></div>
    </section>
  </div>;
}
