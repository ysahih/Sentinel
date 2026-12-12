import { useRef, useState, type FormEvent } from "react";

import { useCan } from "../session";
import { api, type DocumentOut, type PackSummary, type UploadResult } from "../api";
import { when } from "../format";
import { useLoad } from "../hooks";

export function DocumentsPage({ pack }: { pack: PackSummary }) {
  const canOperate = useCan("operator");
  const documents = useLoad(() => api.documents(pack.name), [pack.name]);
  const [open, setOpen] = useState<string>();

  return (
    <section>
      <h1 className="page-title">Documents</h1>
      <p className="lede">
        PDF, Word and Markdown files. Where the pack defines fields for a document type, they are
        extracted on upload and checked against the pack's alert rules.
      </p>
      {canOperate ? (
        <UploadForm pack={pack} onUploaded={documents.reload} />
      ) : (
        <p className="quiet">Uploading needs the operator role; you are signed in as a viewer.</p>
      )}
      {documents.error && (
        <p role="alert" className="error">
          The documents could not be loaded: {documents.error}
        </p>
      )}
      {documents.data && documents.data.length === 0 && (
        <p className="empty">No documents yet. Upload one above to start asking questions.</p>
      )}
      {documents.data && documents.data.length > 0 && (
        <table className="ledger">
          <caption className="visually-hidden">Documents in {pack.title}</caption>
          <thead>
            <tr>
              <th scope="col">Document</th>
              <th scope="col">Type</th>
              <th scope="col">Language</th>
              <th scope="col" className="num">
                Passages
              </th>
              <th scope="col">Fields</th>
              <th scope="col">Added</th>
            </tr>
          </thead>
          <tbody>
            {documents.data.map((doc) => (
              <DocumentRow
                key={doc.id}
                doc={doc}
                open={open === doc.id}
                toggle={() => setOpen(open === doc.id ? undefined : doc.id)}
              />
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function DocumentRow({ doc, open, toggle }: { doc: DocumentOut; open: boolean; toggle: () => void }) {
  const fields = doc.extracted ? Object.entries(doc.extracted) : [];
  return (
    <>
      <tr>
        <th scope="row">
          <span className="doc-title">{doc.title ?? doc.source_name}</span>
          <span className="doc-file">{doc.source_name}</span>
        </th>
        <td>{doc.document_type}</td>
        <td>{doc.language.toUpperCase()}</td>
        <td className="num">{doc.chunk_count}</td>
        <td>
          {doc.extraction_status === "ok" ? (
            <button type="button" className="link" aria-expanded={open} onClick={toggle}>
              {open ? "Hide" : "Show"} {fields.length} fields
            </button>
          ) : doc.extraction_status === "failed" ? (
            <span className="status failed" title={doc.extraction_error ?? undefined}>
              Extraction failed
            </span>
          ) : (
            <span className="quiet">None</span>
          )}
        </td>
        <td>{when(doc.created_at)}</td>
      </tr>
      {open && (
        <tr className="fields-row">
          <td colSpan={6}>
            <dl className="fields">
              {fields.map(([key, value]) => (
                <div key={key}>
                  <dt>{key.replaceAll("_", " ")}</dt>
                  <dd>{formatField(value)}</dd>
                </div>
              ))}
            </dl>
          </td>
        </tr>
      )}
    </>
  );
}

function formatField(value: unknown): string {
  if (value === null || value === undefined) return "not stated";
  if (Array.isArray(value)) {
    if (value.length === 0) return "none";
    return value.map((v) => (typeof v === "object" ? describeObject(v) : String(v))).join("; ");
  }
  if (typeof value === "object") return describeObject(value);
  if (typeof value === "boolean") return value ? "yes" : "no";
  return String(value);
}

function describeObject(value: object): string {
  return Object.values(value)
    .filter((v) => v !== null && v !== "")
    .join(", ");
}

function UploadForm({ pack, onUploaded }: { pack: PackSummary; onUploaded: () => void }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [documentType, setDocumentType] = useState(pack.document_types[0]?.name ?? "");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<UploadResult>();
  const [error, setError] = useState<string>();

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const file = fileRef.current?.files?.[0];
    if (!file) return;
    setBusy(true);
    setError(undefined);
    setResult(undefined);
    try {
      setResult(await api.upload(pack.name, file, documentType));
      if (fileRef.current) fileRef.current.value = "";
      onUploaded();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="upload" onSubmit={submit}>
      <label>
        <span>File</span>
        <input ref={fileRef} type="file" accept=".pdf,.docx,.md,.markdown,.txt" required />
      </label>
      <label>
        <span>Type</span>
        <select value={documentType} onChange={(event) => setDocumentType(event.target.value)}>
          {pack.document_types.map((t) => (
            <option key={t.name} value={t.name} title={t.description}>
              {t.name}
            </option>
          ))}
        </select>
      </label>
      <button type="submit" disabled={busy}>
        {busy ? "Indexing…" : "Upload"}
      </button>
      <p className="upload-status" aria-live="polite">
        {result && uploadMessage(result)}
        {error && <span className="error">Upload failed: {error}</span>}
      </p>
    </form>
  );
}

function uploadMessage(result: UploadResult): string {
  const name = result.document.source_name;
  const alerts =
    result.alert_ids.length > 0 ? ` It raised ${result.alert_ids.length} alert(s).` : "";
  if (result.outcome === "unchanged") return `${name} is already indexed with the same content.`;
  const verb = result.outcome === "created" ? "Indexed" : "Re-indexed";
  return `${verb} ${name} into ${result.document.chunk_count} passages.${alerts}`;
}
