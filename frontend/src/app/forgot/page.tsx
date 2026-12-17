"use client";

import { useState } from "react";
import axios, { AxiosError } from "axios";
import { useRouter } from "next/navigation";
import { Loader2, Mail, MailCheck } from "lucide-react";
import { domainBase } from "@/components/BaseDomain";
import AuthFrame, { authField, authLink, authSubmit } from "@/components/shell/AuthFrame";
import { Input } from "@/components/ui/input";

export default function ForgotPage() {
  const [email, setEmail] = useState<string>("");
  const [forgetSuccessful, setForgetSuccessful] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const router = useRouter();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(false);
    setErrorMessage("");

    try {
      if (typeof window !== "undefined") {
        const currentUrl = window.location.href;
        const domain = new URL(currentUrl).hostname;
        const url = `https://api.${domainBase()}/api/v1/users/forgotPassword`;

        const response = await axios.post(
          url,
          { email, url: domain },
          { withCredentials: true }
        );

        setForgetSuccessful(true);
      }
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
    } catch (err: AxiosError | any) {
      setError(true);
      if (err.response && err.response.data) {
        setErrorMessage(err.response.data.message || "An error occurred.");
      } else {
        setErrorMessage("Something went wrong. Please try again.");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthFrame kicker="Reset password" title="Forgot your password?" lead="Enter your email and we'll send you a link to reset it.">
      {forgetSuccessful ? (
        <div role="status" className="flex items-start gap-3 rounded-xl border border-glow/30 bg-glow/5 p-4">
          <MailCheck className="mt-0.5 h-5 w-5 shrink-0 text-glow" />
          <p className="m-0 text-sm leading-relaxed text-muted-foreground">Check your email for the reset link.</p>
        </div>
      ) : (
        <form method="post" onSubmit={handleSubmit} className="space-y-5">
          <Input
            type="email"
            name="email"
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="Email address"
            aria-label="Email address"
            error={error ? errorMessage : ""}
            leftIcon={<Mail className="h-4 w-4" />}
            className={authField}
          />
          <button type="submit" disabled={loading} className={authSubmit}>
            {loading && <Loader2 className="h-4 w-4 animate-spin" />}
            {loading ? "Sending..." : "Send reset link"}
          </button>
        </form>
      )}

      <p className="mb-0 mt-5 text-center text-sm text-muted-foreground">
        Remembered it?{" "}
        <button type="button" onClick={() => router.push("/login")} className={authLink}>
          Sign in
        </button>
      </p>
    </AuthFrame>
  );
}
