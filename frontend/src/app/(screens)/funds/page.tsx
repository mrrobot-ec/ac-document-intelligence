import { PageHeader } from "@/components/shell/page-header";
import { FundsList } from "@/components/funds/funds-list";

export default function FundsPage() {
  return (
    <>
      <PageHeader eyebrow="Workspace" title="Funds" subtitle="The full extracted profile of each manager." />
      <FundsList />
    </>
  );
}
