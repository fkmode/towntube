"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { useSession } from "@/components/SessionContext";

/**
 * /login route: when authentication is required and the visitor is not logged in,
 * AppShell renders the LoginScreen in place of this page. When already authenticated,
 * simply send the user back to the dashboard.
 */
export default function LoginPage() {
  const router = useRouter();
  const { session } = useSession();

  useEffect(() => {
    if (session?.authenticated) router.replace("/");
  }, [session?.authenticated, router]);

  return null;
}
