import { PageHeader } from "@/components/shell/page-header";
import { ReviewScreen } from "@/components/review/review-screen";
export default function ReviewPage() {
  return (
    <>
      <PageHeader eyebrow="Workspace" title="Review queue" subtitle="Resolve everything the pipeline couldn't fully verify." />
      <ReviewScreen />
    </>
  );
}
