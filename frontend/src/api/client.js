import axios from "axios";
import { supabase, isSupabaseConfigured } from "../lib/supabase";

export const BACKEND_URL = import.meta.env.VITE_API_URL || "http://127.0.0.1:5000";

export async function getAccessToken() {
  if (isSupabaseConfigured && supabase) {
    try {
      const { data } = await supabase.auth.getSession();
      if (data?.session?.access_token) {
        return data.session.access_token;
      }
    } catch {
      // Fall back to localStorage token if session lookup fails
    }
  }

  if (typeof window !== "undefined") {
    try {
      return window.localStorage.getItem("talentscan_access_token") || null;
    } catch {
      return null;
    }
  }

  return null;
}

const attachAuthHeader = async (config) => {
  const token = await getAccessToken();
  if (token) {
    config.headers = config.headers || {};
    if (typeof config.headers.set === "function") {
      if (!config.headers.has("Authorization")) {
        config.headers.set("Authorization", `Bearer ${token}`);
      }
    } else if (!config.headers.Authorization && !config.headers.authorization) {
      config.headers.Authorization = `Bearer ${token}`;
    }
  }
  return config;
};

const apiClient = axios.create({
  baseURL: BACKEND_URL,
  timeout: 15000,
});

apiClient.interceptors.request.use(attachAuthHeader);

// Attach to global default axios as well so legacy imports inherit Bearer auth
const GLOBAL_AXIOS_INTERCEPTOR_KEY = Symbol.for("talentscan.globalAxiosAuthInterceptor");
if (globalThis[GLOBAL_AXIOS_INTERCEPTOR_KEY] !== undefined) {
  axios.interceptors.request.eject(globalThis[GLOBAL_AXIOS_INTERCEPTOR_KEY]);
}
globalThis[GLOBAL_AXIOS_INTERCEPTOR_KEY] = axios.interceptors.request.use(attachAuthHeader);

export async function authFetch(urlOrPath, options = {}) {
  const isAbsolute = /^https?:\/\//i.test(urlOrPath);
  const url = isAbsolute
    ? urlOrPath
    : `${BACKEND_URL}${urlOrPath.startsWith("/") ? "" : "/"}${urlOrPath}`;

  const headers = new Headers(options.headers || {});
  const token = await getAccessToken();
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  return fetch(url, {
    ...options,
    headers,
  });
}

export default apiClient;
