import { Fragment, type ReactNode } from "react";

interface MarkdownTextProps {
  text: string;
}

const INLINE_TOKEN_RE =
  /(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*|~~[^~\n]+~~|https?:\/\/[^\s<>()]+|(?<![A-Za-z0-9._-])@[a-zA-Z0-9_-]{2,64}|(?<![A-Za-z0-9._-])#[a-zA-Z0-9_-]{1,80})/g;

function renderInline(line: string, keyPrefix: string): ReactNode[] {
  const parts: ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  INLINE_TOKEN_RE.lastIndex = 0;

  while ((match = INLINE_TOKEN_RE.exec(line)) !== null) {
    if (match.index > lastIndex) {
      parts.push(line.slice(lastIndex, match.index));
    }
    const token = match[0];
    const key = `${keyPrefix}-${match.index}`;

    if (token.startsWith("`") && token.endsWith("`")) {
      parts.push(
        <code key={key} className="md-inline-code">
          {token.slice(1, -1)}
        </code>
      );
    } else if (token.startsWith("**") && token.endsWith("**")) {
      parts.push(<strong key={key}>{token.slice(2, -2)}</strong>);
    } else if (token.startsWith("*") && token.endsWith("*")) {
      parts.push(<em key={key}>{token.slice(1, -1)}</em>);
    } else if (token.startsWith("~~") && token.endsWith("~~")) {
      parts.push(<del key={key}>{token.slice(2, -2)}</del>);
    } else if (token.startsWith("http://") || token.startsWith("https://")) {
      parts.push(
        <a key={key} href={token} target="_blank" rel="noreferrer" className="md-link">
          {token}
        </a>
      );
    } else if (token.startsWith("@")) {
      parts.push(
        <span key={key} className="md-mention">
          {token}
        </span>
      );
    } else if (token.startsWith("#")) {
      parts.push(
        <span key={key} className="md-channel-ref">
          {token}
        </span>
      );
    } else {
      parts.push(token);
    }
    lastIndex = match.index + token.length;
  }

  if (lastIndex < line.length) {
    parts.push(line.slice(lastIndex));
  }
  return parts;
}

export function MarkdownText({ text }: MarkdownTextProps) {
  const segments = text.split(/(```[\s\S]*?```)/g);

  return (
    <div className="md-root">
      {segments.map((seg, idx) => {
        if (seg.startsWith("```") && seg.endsWith("```") && seg.length >= 6) {
          const inner = seg.slice(3, -3);
          const firstNewline = inner.indexOf("\n");
          const lang =
            firstNewline >= 0 ? inner.slice(0, firstNewline).trim() : "";
          const code =
            firstNewline >= 0 ? inner.slice(firstNewline + 1) : inner;

          return (
            <pre key={`code-${idx}`} className="md-code-block">
              {lang && <div className="md-code-lang">{lang}</div>}
              <code>{code}</code>
            </pre>
          );
        }

        const lines = seg.split("\n");
        return (
          <Fragment key={`txt-${idx}`}>
            {lines.map((line, lineIdx) => (
              <Fragment key={`ln-${idx}-${lineIdx}`}>
                {lineIdx > 0 && <br />}
                {renderInline(line, `${idx}-${lineIdx}`)}
              </Fragment>
            ))}
          </Fragment>
        );
      })}
    </div>
  );
}
