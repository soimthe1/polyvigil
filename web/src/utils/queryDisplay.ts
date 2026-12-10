// Small pure display helpers shared between the Query Analysis list
// (pages/QueryAnalysis.tsx) and its detail drawer (components/
// QueryDetailDrawer.tsx) - pulled out to a shared module rather than one
// importing from the other, which would create a circular import between
// the page and the component it renders.

// Purely a display transform over real sql_text - the first keyword of a
// captured statement, never a fabricated classification. "OTHER" covers
// anything this simple heuristic doesn't recognize (e.g. a batch starting
// with a comment or a DECLARE block).
export function inferQueryType(sql: string): string {
  const match = sql.trim().match(/^(SELECT|INSERT|UPDATE|DELETE|EXEC(?:UTE)?|MERGE|CREATE|ALTER|DROP|WITH)\b/i);
  return match ? match[1].toUpperCase().replace("EXECUTE", "EXEC") : "OTHER";
}

export function shortId(hash: string): string {
  return `QRY-${hash.slice(0, 8).toUpperCase()}`;
}
