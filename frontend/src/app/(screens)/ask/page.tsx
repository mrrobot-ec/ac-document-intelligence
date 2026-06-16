import { PageHeader } from "@/components/shell/page-header";
import { AskScreen } from "@/components/ask/ask-screen";

export default function AskPage() {
  return (
    <>
      <PageHeader eyebrow="Intelligence" title="Ask" subtitle="Natural-language questions, grounded answers with a trace." />
      <AskScreen />
    </>
  );
}
