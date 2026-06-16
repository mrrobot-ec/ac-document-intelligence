import { PageHeader } from "@/components/shell/page-header";
import { ReturnsExplorer } from "@/components/returns/returns-explorer";

export default function ReturnsPage() {
  return (
    <>
      <PageHeader eyebrow="Workspace" title="Returns Explorer" subtitle="Funds × months, with click-to-source provenance." />
      <ReturnsExplorer />
    </>
  );
}
