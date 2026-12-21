/** Build the in-app invite link path and absolute URL. */
export function invitePath(token: string): string {
  return `/join/${encodeURIComponent(token)}`;
}

export function buildInviteUrl(origin: string, token: string): string {
  return new URL(invitePath(token), origin).toString();
}
