"use client";

import { useState } from "react";
import * as authApi from "@/lib/api/auth";
import { useRouter } from "next/navigation";
import { Loader2, Lock, Mail, MailCheck, User } from "lucide-react";
import AuthFrame, { authField, authLink, authSubmit } from "@/components/shell/AuthFrame";
import { showSuccessToast, showErrorToast } from "@/utils/toast";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { signupSchema, SignupFormData } from "@/lib/schemas/auth";
import { useMutation } from "@tanstack/react-query";
import { Input } from "@/components/ui/input";

export default function SignupPage() {
  const [verifyEmail, setVerifyEmail] = useState(false);
  const router = useRouter();

  const {
    register,
    handleSubmit,
    getValues,
    formState: { errors },
  } = useForm<SignupFormData>({
    resolver: zodResolver(signupSchema),
    defaultValues: {
      name: "",
      email: "",
      password: "",
      confirm_password: "",
    }
  });

  const signupMutation = useMutation({
    mutationFn: (data: SignupFormData) => authApi.signup({
      email: data.email,
      password: data.password,
      password_confirm: data.confirm_password,
      name: data.name
    }),
    onSuccess: () => {
      showSuccessToast("Account created successfully!");
      setVerifyEmail(true);
    },
    onError: (error: any) => {
      const errorMessage =
        error.response?.data?.message ||
        error.response?.data?.error ||
        "An error occurred during signup. Please try again.";
      
      // If the API returns the specific error array format mentioned
      if (error.response?.data?.errors && Array.isArray(error.response.data.errors)) {
        error.response.data.errors.forEach((err: any) => {
          showErrorToast(`${err.field.replace('body.', '')}: ${err.message}`);
        });
      } else {
        showErrorToast(errorMessage);
      }
    }
  });

  const onSubmit = (data: SignupFormData) => {
    signupMutation.mutate(data);
  };

  if (verifyEmail) {
    return (
      <AuthFrame kicker="Almost there" title="Check your email." lead="One link to confirm, and your assistant is yours.">
        <div className="space-y-5">
          <div className="flex items-start gap-3 rounded-xl border border-glow/30 bg-glow/5 p-4">
            <MailCheck className="mt-0.5 h-5 w-5 shrink-0 text-glow" />
            <p className="m-0 text-sm leading-relaxed text-muted-foreground">
              We&apos;ve sent a verification link to <strong className="text-foreground">{getValues("email")}</strong>. Check your inbox and your spam folder.
            </p>
          </div>
          <button type="button" onClick={() => router.push("/login")} className={authSubmit}>
            Go to sign in
          </button>
        </div>
      </AuthFrame>
    );
  }

  return (
    <AuthFrame kicker="Create account" title="Meet your assistant." lead="An account keeps your agents, workflows and settings together.">
      {/* method="post": see the login page; a password must never reach the address bar. */}
      <form method="post" onSubmit={handleSubmit(onSubmit)} className="space-y-5" noValidate>
        <div className="space-y-3">
          <Input
            {...register("name")}
            type="text"
            autoComplete="name"
            placeholder="Full name"
            aria-label="Full name"
            error={errors.name?.message}
            leftIcon={<User className="h-4 w-4" />}
            className={authField}
          />
          <Input
            {...register("email")}
            type="email"
            autoComplete="email"
            placeholder="Email address"
            aria-label="Email address"
            error={errors.email?.message}
            leftIcon={<Mail className="h-4 w-4" />}
            className={authField}
          />
          <Input
            {...register("password")}
            type="password"
            autoComplete="new-password"
            placeholder="Password"
            aria-label="Password"
            error={errors.password?.message}
            leftIcon={<Lock className="h-4 w-4" />}
            className={authField}
          />
          <Input
            {...register("confirm_password")}
            type="password"
            autoComplete="new-password"
            placeholder="Confirm password"
            aria-label="Confirm password"
            error={errors.confirm_password?.message}
            leftIcon={<Lock className="h-4 w-4" />}
            className={authField}
          />
        </div>

        <button type="submit" disabled={signupMutation.isPending} className={authSubmit} data-testid="signup-submit">
          {signupMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
          {signupMutation.isPending ? "Creating account..." : "Create account"}
        </button>

        <p className="m-0 text-center text-sm text-muted-foreground">
          Already have an account?{" "}
          <button type="button" onClick={() => router.push("/login")} className={authLink}>
            Sign in
          </button>
        </p>
      </form>
    </AuthFrame>
  );
}
