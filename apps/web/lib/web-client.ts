import { ApiClient } from "@/lib/api/client";
import { AuthManager } from "@/lib/auth/auth-manager";
import { getApiBaseUrl } from "@/lib/config";

export interface WebClient {
  auth: AuthManager;
  api: ApiClient;
}

let singleton: WebClient | null = null;

/** Lazily construct the browser client; never called during SSR render. */
export function getWebClient(): WebClient {
  if (singleton === null) {
    const baseUrl = getApiBaseUrl();
    const auth = new AuthManager({ baseUrl });
    const api = new ApiClient(auth, { baseUrl });
    singleton = { auth, api };
  }
  return singleton;
}

export function resetWebClientForTests(): void {
  singleton?.auth.dispose();
  singleton = null;
}
