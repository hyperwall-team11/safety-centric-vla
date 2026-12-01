export type StateRecoveryMode =
  | "INITIAL"
  | "RESUMED"
  | "FULL_RESYNC"
  | "LIVE"
  | "HEARTBEAT";

export type StateSnapshotMessage = {
  type?: string;
  revision?: number;
  stream_id?: string;
  recovery_mode?: StateRecoveryMode;
  resume_from_revision?: number | null;
};

export function buildStateStreamUrl(
  base: string,
  currentHref: string,
  sinceRevision?: number,
  sinceStreamId?: string,
): string {
  const url = new URL(`${base}/ws/state`, currentHref);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  if (sinceRevision !== undefined) {
    url.searchParams.set("since_revision", String(sinceRevision));
    if (sinceStreamId) url.searchParams.set("since_stream_id", sinceStreamId);
  }
  return url.toString();
}

export function shouldRefreshFromSnapshot(
  previousRevision: number | undefined,
  message: StateSnapshotMessage,
  previousStreamId?: string,
): message is StateSnapshotMessage & { revision: number } {
  if (
    message.type !== "STATE_SNAPSHOT"
    || !Number.isSafeInteger(message.revision)
    || (message.revision as number) < 0
  ) {
    return false;
  }
  return (
    previousRevision === undefined
    || message.stream_id !== previousStreamId
    || message.recovery_mode === "FULL_RESYNC"
    || message.revision !== previousRevision
  );
}
