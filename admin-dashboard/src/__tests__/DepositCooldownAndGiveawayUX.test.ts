import { test, describe } from "node:test";
import assert from "node:assert/strict";
import { MarketApiError } from "../lib/api/market";

describe("Deposit Cooldown & Giveaway UX Logic", () => {
  test("MarketApiError correctly holds status, code, and retryAfterSeconds", () => {
    const err = new MarketApiError(
      429,
      "Please wait 110 seconds before creating another deposit request.",
      "DEPOSIT_COOLDOWN_ACTIVE",
      { detail: { retry_after_seconds: 110 } },
      110
    );

    assert.equal(err.status, 429);
    assert.equal(err.code, "DEPOSIT_COOLDOWN_ACTIVE");
    assert.equal(err.retryAfterSeconds, 110);
    assert.ok(err.message.includes("110 seconds"));
  });

  test("Countdown timer formatting (MM:SS)", () => {
    const formatTime = (secs: number) => {
      const m = Math.floor(secs / 60);
      const s = secs % 60;
      return `${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}`;
    };

    assert.equal(formatTime(120), "02:00");
    assert.equal(formatTime(102), "01:42");
    assert.equal(formatTime(65), "01:05");
    assert.equal(formatTime(59), "00:59");
    assert.equal(formatTime(9), "00:09");
    assert.equal(formatTime(0), "00:00");
  });

  test("Cooldown countdown decrement and auto-enable boundary", () => {
    let remaining = 3;
    const tick = () => {
      remaining = remaining <= 1 ? 0 : remaining - 1;
    };

    assert.equal(remaining > 0, true); // initial active
    tick();
    assert.equal(remaining, 2);
    tick();
    assert.equal(remaining, 1);
    tick();
    assert.equal(remaining, 0); // reached zero
    assert.equal(remaining > 0, false); // automatically re-enabled
  });

  test("Giveaway celebration trigger logic: ONLY on WIN", () => {
    let triggered = false;
    const handlePickResult = (type: string) => {
      if (type === "WIN") {
        triggered = true;
      }
    };

    // LOSS should not trigger
    handlePickResult("LOSS");
    assert.equal(triggered, false);

    // ERROR should not trigger
    handlePickResult("ERROR");
    assert.equal(triggered, false);

    // WIN triggers
    handlePickResult("WIN");
    assert.equal(triggered, true);
  });

  test("Giveaway celebration deduplication: will not fire twice for same win", () => {
    let celebrationCount = 0;
    let isShowing = false;

    const triggerCelebration = () => {
      if (!isShowing) {
        isShowing = true;
        celebrationCount++;
      }
    };

    triggerCelebration();
    assert.equal(celebrationCount, 1);
    assert.equal(isShowing, true);

    // Subsequent trigger attempt while showing is ignored
    triggerCelebration();
    assert.equal(celebrationCount, 1);
  });

  test("Giveaway matrix active cooldown calculation", () => {
    const computeActiveCooldown = (params: {
      canPick: boolean;
      giveawayTickets: number;
      bonusCooldownSeconds: number;
      freeCooldownSeconds: number;
    }) => {
      if (params.canPick) return 0;
      return params.giveawayTickets > 0 && params.bonusCooldownSeconds > 0
        ? params.bonusCooldownSeconds
        : params.freeCooldownSeconds;
    };

    // Case 1: Can pick -> cooldown is 0
    assert.equal(
      computeActiveCooldown({
        canPick: true,
        giveawayTickets: 0,
        bonusCooldownSeconds: 0,
        freeCooldownSeconds: 0,
      }),
      0
    );

    // Case 2: Free attempt consumed, 0 bonus tickets -> returns free cooldown (e.g. 107s)
    assert.equal(
      computeActiveCooldown({
        canPick: false,
        giveawayTickets: 0,
        bonusCooldownSeconds: 0,
        freeCooldownSeconds: 107,
      }),
      107
    );

    // Case 3: Bonus attempt consumed with tickets remaining -> returns bonus cooldown (e.g. 45s)
    assert.equal(
      computeActiveCooldown({
        canPick: false,
        giveawayTickets: 2,
        bonusCooldownSeconds: 45,
        freeCooldownSeconds: 1200,
      }),
      45
    );
  });
});
