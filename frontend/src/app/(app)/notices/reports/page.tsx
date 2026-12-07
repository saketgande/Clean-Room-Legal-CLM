import { redirect } from "next/navigation";

/* The reports moved onto the dashboard. */
export default function NoticeReportsPage(): never {
  redirect("/notices");
}
