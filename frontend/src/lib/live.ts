import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { API_BASE } from "../api/client";

export type LiveState = "connecting" | "live" | "offline";

const DEBOUNCE_MS = 300;

/**
 * Follow review changes as they happen (Server-Sent Events). Each change makes the lists and the
 * open review fetch fresh data. The browser reconnects by itself when the connection drops.
 */
export function useLiveReviews(): LiveState {
  const client = useQueryClient();
  const [state, setState] = useState<LiveState>("connecting");

  useEffect(() => {
    if (typeof EventSource === "undefined") {
      setState("offline");
      return;
    }
    const source = new EventSource(`${API_BASE}/api/v1/reviews/stream`, { withCredentials: true });
    let timer: ReturnType<typeof setTimeout> | undefined;

    source.onopen = () => setState("live");
    source.onerror = () => setState("offline");
    source.addEventListener("review", () => {
      // Several changes can arrive together: one refresh is enough.
      clearTimeout(timer);
      timer = setTimeout(() => {
        void client.invalidateQueries({ queryKey: ["reviews"] });
        void client.invalidateQueries({ queryKey: ["review"] });
        void client.invalidateQueries({ queryKey: ["usage"] });
      }, DEBOUNCE_MS);
    });

    return () => {
      clearTimeout(timer);
      source.close();
    };
  }, [client]);

  return state;
}
