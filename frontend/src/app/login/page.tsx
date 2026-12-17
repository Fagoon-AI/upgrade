"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Loader2, Lock, Mail } from "lucide-react";
import AuthFrame, { authField, authLink, authSubmit } from "@/components/shell/AuthFrame";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { loginSchema, LoginFormData } from "@/lib/schemas/auth";
import { useMutation } from "@tanstack/react-query";
import { Input } from "@/components/ui/input";
import { login } from "@/lib/api/auth";
import { showErrorToast, showSuccessToast } from "@/utils/toast";

const LoginPage = () => {
  const router = useRouter();
  const [rememberMe, setRememberMe] = useState(true);

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<LoginFormData>({
    resolver: zodResolver(loginSchema),
  });


  const loginMutation = useMutation({
    mutationFn: login,
    onSuccess: async (response) => {
      const token = response.access_token || response.token || response.data?.token || response.data?.access_token;
      showSuccessToast("Login Successful!");
      if (token) {
        localStorage.setItem("access_token", token);
        localStorage.setItem("upgrade-token", token);
      }

      localStorage.removeItem('chat');
      router.push("/live");
    },
    onError: ()=> {
      showErrorToast("Error Logging in!")
    }
  });

  const onSubmit = (data: LoginFormData) => {
    loginMutation.mutate(data);
  };

  const errorMessage = (loginMutation.error as any)?.response?.data?.message ||
    (loginMutation.error as any)?.response?.data?.error ||
    loginMutation.error?.message;

  return (
    <AuthFrame kicker="Sign in" title="Welcome back." lead="Your assistant is on standby.">
      {errorMessage && (
        <div role="alert" className="mb-4 rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-400">
          {errorMessage}
        </div>
      )}

      {/* method="post": if the button is pressed before the page is ready, the
          browser's own submit must never put the password in the address bar. */}
      <form method="post" onSubmit={handleSubmit(onSubmit)} className="space-y-5" noValidate>
        <div className="space-y-3">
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
            autoComplete="current-password"
            placeholder="Password"
            aria-label="Password"
            error={errors.password?.message}
            leftIcon={<Lock className="h-4 w-4" />}
            className={authField}
          />
        </div>

        <div className="flex items-center justify-between text-sm">
          <label className="flex cursor-pointer items-center gap-2 text-muted-foreground">
            <input
              type="checkbox"
              checked={rememberMe}
              onChange={(e) => setRememberMe(e.target.checked)}
              className="h-4 w-4 rounded border-input bg-transparent accent-[hsl(var(--glow))]"
            />
            Remember me
          </label>
          <button type="button" onClick={() => router.push("/forgot")} className={authLink}>
            Forgot password?
          </button>
        </div>

        <button type="submit" disabled={loginMutation.isPending} className={authSubmit} data-testid="login-submit">
          {loginMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
          {loginMutation.isPending ? "Signing in..." : "Sign in"}
        </button>

        <p className="m-0 text-center text-sm text-muted-foreground">
          Don&apos;t have an account?{" "}
          <button type="button" onClick={() => router.push("/signup")} className={authLink}>
            Sign up
          </button>
        </p>
      </form>
    </AuthFrame>
  );
};

export default LoginPage;
