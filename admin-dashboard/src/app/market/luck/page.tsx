"use client";

import React from "react";
import { EventsSubNav } from "@/components/market/EventsSubNav";
import { LuckArenaView } from "@/components/market/LuckArenaView";

export default function MarketLuckPage() {
  return (
    <div className="pb-12">
      <EventsSubNav />
      <LuckArenaView />
    </div>
  );
}
