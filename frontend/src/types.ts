export type Method = "GET" | "HEAD" | "POST";

export interface Endpoint {
  id: number;
  name: string;
  url: string;
  method: Method;
  timeout: number;
  /** Seconds between automatic checks; null/undefined when the endpoint is only checked by hand. */
  interval_seconds?: number | null;
  /** The API shows only the host of the webhook URL (the full URL often holds a secret token). */
  webhook_url?: string | null;
  has_webhook?: boolean;
  /** 1 = last check succeeded, 0 = failed, undefined = never checked */
  success?: number | null;
  status_code?: number | null;
  response_time_ms?: number | null;
  last_checked?: string | null;
}

export interface Check {
  id?: number;
  endpoint_id: number;
  endpoint_name?: string;
  timestamp: string;
  status_code: number | null;
  response_time_ms: number | null;
  success: number | boolean;
  error_message: string | null;
}

export interface Stats {
  total_endpoints: number;
  healthy_endpoints: number;
  unhealthy_endpoints: number;
  average_response_time_ms: number | null;
  recent_checks: Check[];
  success_count: number;
  failure_count: number;
}

export interface EndpointForm {
  name: string;
  url: string;
  method: Method;
  timeout: number;
  /** Text so the box can be empty; empty means "no automatic checks". */
  interval_seconds: string;
  /** Empty means "no webhook". */
  webhook_url: string;
}

export const EMPTY_FORM: EndpointForm = { name: "", url: "", method: "GET", timeout: 5, interval_seconds: "", webhook_url: "" };

/** The body the backend expects: empty optional boxes become null. */
export function formBody(form: EndpointForm) {
  const interval = form.interval_seconds.trim();
  const webhook = form.webhook_url.trim();
  return { ...form, interval_seconds: interval === "" ? null : Number(interval), webhook_url: webhook === "" ? null : webhook };
}

export const TABS = ["Overview", "Endpoints", "Analytics", "History", "Settings"] as const;
export type Tab = (typeof TABS)[number];
