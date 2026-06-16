import { PageHeader } from "@/components/shell/page-header";
import { ObservabilityScreen } from "@/components/observability/observability-screen";

export default function ObservabilityPage() {
  return (
    <>
      <PageHeader eyebrow="Intelligence" title="Observability" subtitle="Cost, latency, quality, and model choice." />
      <ObservabilityScreen />
    </>
  );
}
