import { useEffect, useState } from "react";
import { marked } from "marked";
import { api } from "../api";

export default function PolicyPage() {
  const [html, setHtml] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .policy()
      // The policy markdown is a file shipped with the backend, not user content.
      .then((p) => setHtml(marked.parse(p.markdown, { async: false })))
      .catch((e) => setError(String(e.message ?? e)));
  }, []);

  if (error) return <div className="panel error-box">{error}</div>;
  return <article className="panel policy" dangerouslySetInnerHTML={{ __html: html }} />;
}
