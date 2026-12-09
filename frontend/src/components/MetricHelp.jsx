export default function MetricHelp({ help, onTry }) {
  return (
    <article className="metric-help" aria-label={help.title}>
      <header className="report-header">
        <h2>{help.title}</h2>
      </header>
      {help.sections.map(({ title, text }) => (
        <section className="metric-help-section" key={title}>
          <h3>{title}</h3>
          <p>{text}</p>
        </section>
      ))}
      {help.example && (
        <button className="clarify-btn" type="button" onClick={() => onTry?.(help.example)}>
          试问「{help.example}」
        </button>
      )}
    </article>
  )
}
