export type Method = "GET" | "HEAD" | "POST";

export interface Endpoint {
  id: number;
  name: string;
  url: string;
  method: Method;
  timeout: number;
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
}

export const EMPTY_FORM: EndpointForm = { name: "", url: "", method: "GET", timeout: 5 };

export const TABS = ["Overview", "Endpoints", "Analytics", "History", "Settings"] as const;
export type Tab = (typeof TABS)[number];
