import { PageHeader } from "@/components/shell/page-header";
import { DocumentsScreen } from "@/components/documents/documents-screen";

export default function DocumentsPage() {
  return (
    <>
      <PageHeader eyebrow="Workspace" title="Documents" subtitle="Connect Drive, ingest, and watch the live pipeline." />
      <DocumentsScreen />
    </>
  );
}
