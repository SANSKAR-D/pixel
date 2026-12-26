export interface RelayCredentials {
  relayUrl: string;
  deviceId: string;
  deviceKey: string;
  accessToken: string;
  e2eKey?: string;
}

export interface RelayJob {
  job_id: string;
  device_id?: string;
  text: string;
  status: "queued" | "delivered" | "running" | "done" | "failed" | "expired";
  result?: string | null;
  error?: string | null;
  audio_ref?: string | null;
  photo_ref?: string | null;
}

export function httpToWs(baseUrl: string): string {
  const clean = baseUrl.trim().replace(/\/+$/, "");
  if (clean.startsWith("https://")) return "wss://" + clean.slice("https://".length);
  if (clean.startsWith("http://")) return "ws://" + clean.slice("http://".length);
  return clean;
}

export async function pairPhone(
  relayUrl: string,
  code: string,
  deviceName: string,
): Promise<RelayCredentials> {
  const base = relayUrl.trim().replace(/\/+$/, "");
  const resp = await fetch(`${base}/pair/confirm`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: code.trim().toUpperCase(), device_name: deviceName.trim() }),
  });
  if (!resp.ok) {
    throw new Error(`Pairing failed (${resp.status}): ${await resp.text()}`);
  }
  const data = await resp.json();
  return {
    relayUrl: base,
    deviceId: data.device_id,
    deviceKey: data.device_key,
    accessToken: data.access_token,
  };
}

export async function refreshToken(creds: RelayCredentials): Promise<string> {
  const resp = await fetch(`${creds.relayUrl}/auth/token`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ device_id: creds.deviceId, device_key: creds.deviceKey }),
  });
  if (!resp.ok) {
    throw new Error(`Token refresh failed (${resp.status})`);
  }
  const data = await resp.json();
  return data.access_token;
}

export async function fetchPresence(creds: RelayCredentials): Promise<{ host_online: boolean }> {
  const resp = await fetch(`${creds.relayUrl}/presence`, {
    headers: { Authorization: `Bearer ${creds.accessToken}` },
  });
  if (!resp.ok) throw new Error(`Presence failed (${resp.status})`);
  return resp.json();
}

export async function fetchJobs(creds: RelayCredentials): Promise<RelayJob[]> {
  const resp = await fetch(`${creds.relayUrl}/jobs`, {
    headers: { Authorization: `Bearer ${creds.accessToken}` },
  });
  if (!resp.ok) throw new Error(`Fetch jobs failed (${resp.status})`);
  const data = await resp.json();
  return Array.isArray(data.jobs) ? data.jobs : [];
}

export async function fetchEvents(
  creds: RelayCredentials,
  sinceId: number,
): Promise<Array<{ event_id: number; job_id?: string; event_type: string; payload: Record<string, unknown> }>> {
  const resp = await fetch(`${creds.relayUrl}/events?since_id=${sinceId}`, {
    headers: { Authorization: `Bearer ${creds.accessToken}` },
  });
  if (!resp.ok) throw new Error(`Fetch events failed (${resp.status})`);
  const data = await resp.json();
  return Array.isArray(data.events) ? data.events : [];
}

export async function deleteJob(creds: RelayCredentials, jobId: string): Promise<void> {
  const resp = await fetch(`${creds.relayUrl}/jobs/${encodeURIComponent(jobId)}`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${creds.accessToken}` },
  });
  if (!resp.ok && resp.status !== 404) {
    throw new Error(`Delete job failed (${resp.status})`);
  }
}

export async function clearPendingJobs(creds: RelayCredentials): Promise<number> {
  const resp = await fetch(`${creds.relayUrl}/jobs`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${creds.accessToken}` },
  });
  if (!resp.ok) throw new Error(`Clear jobs failed (${resp.status})`);
  const data = await resp.json();
  return Number(data.deleted || 0);
}

export async function uploadBlob(
  creds: RelayCredentials,
  blob: Blob,
  filename: string,
): Promise<string> {
  const send = (tok: string) => {
    const form = new FormData();
    form.append("file", blob, filename);
    return fetch(`${creds.relayUrl}/upload`, {
      method: "POST",
      headers: { Authorization: `Bearer ${tok}` },
      body: form,
    });
  };
  let resp = await send(creds.accessToken);
  if (resp.status === 401) {
    const fresh = await refreshToken(creds);
    creds.accessToken = fresh;
    resp = await send(fresh);
  }
  if (!resp.ok) throw new Error(`Upload failed (${resp.status}): ${await resp.text()}`);
  const data = await resp.json();
  return data.blob_id;
}

export async function submitJob(
  creds: RelayCredentials,
  payload: { job_id: string; text?: string; audio_ref?: string; photo_ref?: string },
): Promise<RelayJob> {
  const send = (tok: string) =>
    fetch(`${creds.relayUrl}/jobs`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${tok}`,
      },
      body: JSON.stringify(payload),
    });
  let resp = await send(creds.accessToken);
  if (resp.status === 401) {
    const fresh = await refreshToken(creds);
    creds.accessToken = fresh;
    resp = await send(fresh);
  }
  if (!resp.ok) throw new Error(`Job submit failed (${resp.status}): ${await resp.text()}`);
  return resp.json();
}
