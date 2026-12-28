import React from "react";
import { codeToHtml } from "shiki/bundle/web";

const MATH_SYMBOLS: Record<string, string> = {
  "\\log": "log",
  "\\ln": "ln",
  "\\sin": "sin",
  "\\cos": "cos",
  "\\tan": "tan",
  "\\cdot": "·",
  "\\times": "×",
  "\\div": "÷",
  "\\pm": "±",
  "\\le": "≤",
  "\\leq": "≤",
  "\\ge": "≥",
  "\\geq": "≥",
  "\\neq": "≠",
  "\\approx": "≈",
  "\\infty": "∞",
  "\\to": "→",
  "\\rightarrow": "→",
  "\\leftarrow": "←",
  "\\sum": "∑",
  "\\prod": "∏",
  "\\sqrt": "√",
  "\\alpha": "α",
  "\\beta": "β",
  "\\gamma": "γ",
  "\\delta": "δ",
  "\\theta": "θ",
  "\\lambda": "λ",
  "\\mu": "μ",
  "\\pi": "π",
  "\\sigma": "σ",
  "\\omega": "ω",
  "\\Delta": "Δ",
  "\\Theta": "Θ",
  "\\Omega": "Ω",
};

function formatMathText(raw: string): string {
  let out = raw.trim();
  out = out.replace(/\\frac\{([^{}]+)\}\{([^{}]+)\}/g, "($1)/($2)");
  out = out.replace(/\\sqrt\{([^{}]+)\}/g, "√($1)");
  for (const [k, v] of Object.entries(MATH_SYMBOLS)) {
    out = out.split(k).join(v);
  }
  return out.replace(/[{}]/g, "");
}

function renderMathNodes(expr: string, keyPrefix: string): React.ReactNode {
  const formatted = formatMathText(expr);
  const parts = formatted.split(/(\^[A-Za-z0-9()+\-]+|_[A-Za-z0-9()+\-]+)/g);
  return (
    <span key={keyPrefix} className="math-inline">
      {parts.map((p, i) => {
        if (p.startsWith("^")) return <sup key={i}>{p.slice(1)}</sup>;
        if (p.startsWith("_")) return <sub key={i}>{p.slice(1)}</sub>;
        return p;
      })}
    </span>
  );
}

function renderInline(text: string): React.ReactNode[] {
  const tokens = text.split(
    /(`[^`]+`|\$\$[^$]+\$\$|\$[^$\n]+\$|\*\*[^*]+\*\*|\*[^*]+\*|\[[^\]]+\]\(https?:\/\/[^)\s]+\)|https?:\/\/[^\s)]+)/g,
  );
  return tokens.map((tok, idx) => {
    if (tok.startsWith("`") && tok.endsWith("`") && tok.length >= 2) {
      return (
        <code key={idx} className="inline-code">
          {tok.slice(1, -1)}
        </code>
      );
    }
    if (tok.startsWith("$$") && tok.endsWith("$$") && tok.length >= 4) {
      return renderMathNodes(tok.slice(2, -2), `m-${idx}`);
    }
    if (tok.startsWith("$") && tok.endsWith("$") && tok.length >= 2) {
      return renderMathNodes(tok.slice(1, -1), `m-${idx}`);
    }
    if (tok.startsWith("**") && tok.endsWith("**") && tok.length >= 4) {
      return <strong key={idx}>{renderInline(tok.slice(2, -2))}</strong>;
    }
    if (tok.startsWith("*") && tok.endsWith("*") && tok.length >= 3) {
      return <em key={idx}>{renderInline(tok.slice(1, -1))}</em>;
    }
    const mdLink = tok.match(/^\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)$/);
    if (mdLink) {
      return (
        <a key={idx} href={mdLink[2]} target="_blank" rel="noreferrer" className="md-link">
          {renderInline(mdLink[1])}
        </a>
      );
    }
    if (/^https?:\/\//.test(tok)) {
      return (
        <a key={idx} href={tok} target="_blank" rel="noreferrer" className="md-link">
          {tok}
        </a>
      );
    }
    return tok;
  });
}

function CodeBlock({ lang, code }: { lang: string; code: string }) {
  const [copied, setCopied] = React.useState(false);
  const [html, setHtml] = React.useState<string | null>(null);

  React.useEffect(() => {
    let cancelled = false;
    const targetLang = lang.toLowerCase() || "text";
    codeToHtml(code, { lang: targetLang, theme: "github-dark" })
      .catch(() => codeToHtml(code, { lang: "text", theme: "github-dark" }))
      .then((out) => {
        if (!cancelled) setHtml(out);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [code, lang]);

  return (
    <div className="code-block">
      <div className="code-header">
        <span>{lang || "code"}</span>
        <button
          type="button"
          className="code-copy"
          onClick={() => {
            navigator.clipboard?.writeText(code).catch(() => {});
            setCopied(true);
            setTimeout(() => setCopied(false), 1200);
          }}
        >
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      {html ? (
        <div className="shiki-wrap" dangerouslySetInnerHTML={{ __html: html }} />
      ) : (
        <pre>
          <code>{code}</code>
        </pre>
      )}
    </div>
  );
}

export function MarkdownText({ text }: { text: string }) {
  const segments = text.split(/(```[\s\S]*?```)/g);
  return (
    <div className="md-body">
      {segments.map((seg, i) => {
        if (seg.startsWith("```") && seg.endsWith("```")) {
          const inner = seg.slice(3, -3);
          const nl = inner.indexOf("\n");
          const lang = nl >= 0 ? inner.slice(0, nl).trim() : "";
          const code = nl >= 0 ? inner.slice(nl + 1).replace(/\n$/, "") : inner;
          return <CodeBlock key={i} lang={lang} code={code} />;
        }
        const lines = seg.split("\n");
        return (
          <React.Fragment key={i}>
            {lines.map((line, li) => {
              const trimmed = line.trim();
              if (!trimmed) return null;
              const heading = trimmed.match(/^(#{1,4})\s+(.+)$/);
              if (heading) {
                const level = heading[1].length;
                return (
                  <div key={li} className={`md-h md-h${level}`}>
                    {renderInline(heading[2])}
                  </div>
                );
              }
              if (trimmed.startsWith("- ") || trimmed.startsWith("* ") || trimmed.startsWith("• ")) {
                return (
                  <div key={li} className="md-li">
                    <span className="md-bullet">•</span>
                    <span>{renderInline(trimmed.slice(2))}</span>
                  </div>
                );
              }
              const ordered = trimmed.match(/^(\d+\.)\s+(.+)$/);
              if (ordered) {
                return (
                  <div key={li} className="md-li">
                    <span className="md-bullet">{ordered[1]}</span>
                    <span>{renderInline(ordered[2])}</span>
                  </div>
                );
              }
              return (
                <div key={li} className="md-p">
                  {renderInline(trimmed)}
                </div>
              );
            })}
          </React.Fragment>
        );
      })}
    </div>
  );
}
