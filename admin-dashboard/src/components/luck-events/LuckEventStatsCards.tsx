"use client";

import React from "react";
import { LuckEventStatistics } from "@/lib/api/luckEvents";
import { Card, CardContent } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  Trophy,
  Users,
  Flame,
  TrendingUp,
} from "lucide-react";

interface LuckEventStatsCardsProps {
  stats: LuckEventStatistics | null | undefined;
  isLoading?: boolean;
}

export function LuckEventStatsCards({ stats, isLoading }: LuckEventStatsCardsProps) {
  if (isLoading) {
    return (
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {[...Array(4)].map((_, i) => (
          <Card key={i} className="p-4 bg-slate-900/60 border-slate-800">
            <Skeleton className="h-4 w-24 mb-2" />
            <Skeleton className="h-8 w-32" />
          </Card>
        ))}
      </div>
    );
  }

  if (!stats) return null;

  const actualWinRateDisplay =
    stats.actual_win_rate !== null && stats.actual_win_rate !== undefined
      ? `${(stats.actual_win_rate * 100).toFixed(2)}%`
      : "No attempts";

  const expectedWinRateDisplay =
    stats.expected_win_rate !== null && stats.expected_win_rate !== undefined
      ? `${(stats.expected_win_rate * 100).toFixed(2)}%`
      : "N/A";

  const capacityUtilizationDisplay =
    stats.winner_capacity_utilization !== null && stats.winner_capacity_utilization !== undefined
      ? `${(stats.winner_capacity_utilization * 100).toFixed(1)}%`
      : "Unlimited";

  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
      {/* 1. Total Attempts & Unique Players */}
      <Card className="bg-slate-900/70 border-slate-800/80 shadow-md">
        <CardContent className="p-4 flex items-center gap-4">
          <div className="w-10 h-10 rounded-xl bg-indigo-500/10 border border-indigo-500/20 flex items-center justify-center text-indigo-400">
            <Users className="w-5 h-5" />
          </div>
          <div>
            <p className="text-xs font-medium text-slate-400 uppercase tracking-wider">
              Total Plays / Unique
            </p>
            <div className="flex items-baseline gap-2 mt-0.5">
              <span className="text-xl font-bold text-white tracking-tight">
                {stats.total_attempts.toLocaleString()}
              </span>
              <span className="text-xs text-slate-400 font-medium">
                ({stats.unique_players.toLocaleString()} players)
              </span>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* 2. Win Rate (Actual vs Expected) */}
      <Card className="bg-slate-900/70 border-slate-800/80 shadow-md">
        <CardContent className="p-4 flex items-center gap-4">
          <div className="w-10 h-10 rounded-xl bg-emerald-500/10 border border-emerald-500/20 flex items-center justify-center text-emerald-400">
            <Trophy className="w-5 h-5" />
          </div>
          <div>
            <p className="text-xs font-medium text-slate-400 uppercase tracking-wider">
              Win Rate (Actual / Exp.)
            </p>
            <div className="flex items-baseline gap-2 mt-0.5">
              <span className="text-xl font-bold text-emerald-400 tracking-tight">
                {actualWinRateDisplay}
              </span>
              <span className="text-xs text-slate-400 font-medium">
                / {expectedWinRateDisplay}
              </span>
            </div>
            <p className="text-[11px] text-slate-500 mt-0.5">
              {stats.winning_attempts} wins · {stats.losing_attempts} losses
            </p>
          </div>
        </CardContent>
      </Card>

      {/* 3. Tickets Burned & Prize Credited */}
      <Card className="bg-slate-900/70 border-slate-800/80 shadow-md">
        <CardContent className="p-4 flex items-center gap-4">
          <div className="w-10 h-10 rounded-xl bg-amber-500/10 border border-amber-500/20 flex items-center justify-center text-amber-400">
            <Flame className="w-5 h-5" />
          </div>
          <div>
            <p className="text-xs font-medium text-slate-400 uppercase tracking-wider">
              Tickets Burned / Paid
            </p>
            <div className="flex items-baseline gap-2 mt-0.5">
              <span className="text-xl font-bold text-amber-400 tracking-tight">
                {stats.total_tickets_burned.toLocaleString()}
              </span>
              <span className="text-xs text-slate-400 font-medium">
                ({Number(stats.total_prize_credited).toLocaleString()} EGP)
              </span>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* 4. Budget & Winner Capacity Utilization */}
      <Card className="bg-slate-900/70 border-slate-800/80 shadow-md">
        <CardContent className="p-4 flex items-center gap-4">
          <div className="w-10 h-10 rounded-xl bg-purple-500/10 border border-purple-500/20 flex items-center justify-center text-purple-400">
            <TrendingUp className="w-5 h-5" />
          </div>
          <div>
            <p className="text-xs font-medium text-slate-400 uppercase tracking-wider">
              Budget Burn / Capacity
            </p>
            <div className="flex items-baseline gap-2 mt-0.5">
              <span className="text-xl font-bold text-purple-400 tracking-tight">
                {(stats.budget_burn_rate * 100).toFixed(1)}%
              </span>
              <span className="text-xs text-slate-400 font-medium">
                ({capacityUtilizationDisplay})
              </span>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
