import { ApiError } from "@/lib/api/errors";

export function userErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message;
  }
  if (
    error instanceof Error &&
    error.message === "NEXT_PUBLIC_API_URL is not configured"
  ) {
    return "The app is not configured to reach the server.";
  }
  return "Something went wrong. Please try again.";
}
