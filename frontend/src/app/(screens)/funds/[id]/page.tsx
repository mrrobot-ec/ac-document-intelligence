import { FundProfile } from "@/components/funds/fund-profile";

export default async function FundProfilePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <FundProfile id={id} />;
}
