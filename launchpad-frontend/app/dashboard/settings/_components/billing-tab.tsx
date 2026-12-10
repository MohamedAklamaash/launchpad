"use client";

import { CreditCard } from "lucide-react";
import { EmptyState } from "@/components/ui/empty-state";

export function BillingTab() {
  return (
    <section className="space-y-3">
      <h2 className="font-display text-lg font-semibold text-foreground">Billing</h2>
      <EmptyState
        icon={CreditCard}
        title="Launchpad is free during this period."
        description="There is no plan or payment method to set up. Your cloud provider bills you directly for the resources in your account. We will give notice before any charge is introduced."
      />
    </section>
  );
}
