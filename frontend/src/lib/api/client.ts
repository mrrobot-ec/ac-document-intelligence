import createClient from "openapi-fetch";
import type { paths } from "@/lib/api/schema";

const baseUrl = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

/** Typed client — every path/param/response is checked against the backend schema. */
export const api = createClient<paths>({ baseUrl });
