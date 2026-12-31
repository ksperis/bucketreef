/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { acceptPasswordReset } from "../../api/userPasswordResets";
import { isApiError } from "../../api/client";
import BrandMark from "../../components/BrandMark";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { PRODUCT_NAME } from "../../constants/product";
import { useSharedI18n } from "../shared/sharedI18n";
import { AuthButton, AuthInput } from "./AuthFormControls";
import { AuthCard, AuthCenteredPage } from "./AuthSurface";
import { useAuthI18n } from "./authMessages";

export default function ResetPasswordPage() {
  const { text } = useAuthI18n();
  const { text: sharedText } = useSharedI18n();
  const [token, setToken] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [reset, setReset] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pendingRequest = useRef(false);

  useLayoutEffect(() => {
    function readFragment() {
      if (!window.location.hash) return;
      const current = new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "";
      window.history.replaceState(window.history.state, "", window.location.pathname);
      setToken(current);
      setReset(false);
      setError(null);
      setPassword("");
      setConfirmation("");
    }

    readFragment();
    window.addEventListener("hashchange", readFragment);
    return () => window.removeEventListener("hashchange", readFragment);
  }, []);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!token || pendingRequest.current) return;
    if (password !== confirmation) {
      setError(text("passwordsMismatch"));
      return;
    }
    pendingRequest.current = true;
    setSubmitting(true);
    setError(null);
    try {
      await acceptPasswordReset(token, password);
      setReset(true);
      setToken("");
      setPassword("");
      setConfirmation("");
    } catch (cause) {
      const status = isApiError(cause) ? cause.response?.status : undefined;
      if (status === 404 || status === 422) {
        // An unknown, expired, consumed or revoked link all clear the token so
        // the page falls back to the generic "unavailable" state.
        setToken("");
        setPassword("");
        setConfirmation("");
      } else if (status === 400) {
        setError(text("passwordHelp"));
      } else if (status === 429) {
        setError(sharedText("Too many password reset attempts. Please try again later."));
      } else {
        setError(sharedText("Could not reset the password. Please try again."));
      }
    } finally {
      pendingRequest.current = false;
      setSubmitting(false);
    }
  };

  return (
    <AuthCenteredPage radial className="py-10">
      <AuthCard className="max-w-lg p-7 sm:p-8">
        <BrandMark alt={PRODUCT_NAME} className="mb-5 h-16 w-16" />
        <h1 className="text-2xl font-semibold">{sharedText("Reset your password")}</h1>
        <div className="mt-4 space-y-4">
          {reset ? (
            <UiInlineMessage tone="success" role="status">
              {sharedText("Your password has been reset. Sign in with your new password.")}
            </UiInlineMessage>
          ) : !token ? (
            <UiInlineMessage tone="warning" role="alert">
              {sharedText("This password reset link is unavailable. Request a new one from the sign-in page.")}
            </UiInlineMessage>
          ) : (
            <form className="space-y-4" onSubmit={(event) => void submit(event)}>
              <p className="ui-body text-slate-600">{sharedText("Choose a password for your BucketReef account.")}</p>
              {error && <UiInlineMessage tone="error" role="alert">{error}</UiInlineMessage>}
              <AuthInput id="reset-password" label={text("password")} type="password"
                required minLength={12} maxLength={1024} disabled={submitting} autoComplete="new-password"
                value={password} onChange={(event) => setPassword(event.target.value)} />
              <AuthInput id="reset-password-confirmation" label={text("confirmPassword")} type="password"
                required minLength={12} maxLength={1024} disabled={submitting} autoComplete="new-password"
                value={confirmation} onChange={(event) => setConfirmation(event.target.value)} />
              <AuthButton type="submit" disabled={submitting || password.length < 12 || confirmation.length < 12}>
                {sharedText(submitting ? "Resetting password…" : "Reset password")}
              </AuthButton>
            </form>
          )}
          <Link className="font-semibold text-primary-700" to="/login">
            {text("returnToSignIn")}
          </Link>
        </div>
      </AuthCard>
    </AuthCenteredPage>
  );
}