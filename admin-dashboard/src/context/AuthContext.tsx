"use client";

import React, { createContext, useContext, useEffect, useState, useCallback } from "react";
import { useRouter } from "next/navigation";
import { AdminUser } from "@/types/models";
import { getMe, login as apiLogin, logout as apiLogout, exchangeTelegramTicket } from "@/lib/api/auth";
import { ApiError } from "@/types/api";

interface AuthContextType {
  user: AdminUser | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  error: string | null;
  login: (username: string, password: string) => Promise<void>;
  loginWithTelegramTicket: (ticket: string) => Promise<AdminUser>;
  logout: () => Promise<void>;
  refetchUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [user, setUser] = useState<AdminUser | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const refetchUser = useCallback(async () => {
    try {
      setIsLoading(true);
      setError(null);
      const data = await getMe();
      setUser(data);
    } catch (err) {
      setUser(null);
      if (err instanceof ApiError && err.status !== 401) {
        setError(err.message);
      }
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    getMe()
      .then((data) => {
        if (active) {
          setUser(data);
          setIsLoading(false);
        }
      })
      .catch((err) => {
        if (active) {
          setUser(null);
          if (err instanceof ApiError && err.status !== 401) {
            setError(err.message);
          }
          setIsLoading(false);
        }
      });

    return () => {
      active = false;
    };
  }, []);

  const login = async (username: string, password: string) => {
    setIsLoading(true);
    setError(null);
    try {
      const loggedInUser = await apiLogin(username, password);
      setUser(loggedInUser);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Login failed. Please check your credentials.");
      }
      throw err;
    } finally {
      setIsLoading(false);
    }
  };

  const loginWithTelegramTicket = async (ticket: string): Promise<AdminUser> => {
    setIsLoading(true);
    setError(null);
    try {
      const loggedInUser = await exchangeTelegramTicket(ticket);
      setUser(loggedInUser);
      return loggedInUser;
    } catch (err) {
      setUser(null);
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Telegram authentication failed.");
      }
      throw err;
    } finally {
      setIsLoading(false);
    }
  };

  const logout = async () => {
    setIsLoading(true);
    try {
      await apiLogout();
    } catch (err) {
      console.warn("Logout API returned error:", err);
    } finally {
      setUser(null);
      setIsLoading(false);
      router.push("/login");
    }
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        isLoading,
        isAuthenticated: !!user,
        error,
        login,
        loginWithTelegramTicket,
        logout,
        refetchUser,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}
