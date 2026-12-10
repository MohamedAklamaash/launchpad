"use client";

import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Member } from "../_lib/constants";

export function RemoveMemberDialog({
  removeTarget,
  setRemoveTarget,
  removing,
  doRemove,
}: {
  removeTarget: Member | null;
  setRemoveTarget: (m: Member | null) => void;
  removing: boolean;
  doRemove: () => void;
}) {
  return (
    <Dialog
      open={!!removeTarget}
      onOpenChange={(o) => {
        if (!o) setRemoveTarget(null);
      }}
    >
      <DialogContent className="max-w-sm">
        <DialogHeader>
          <DialogTitle className="font-display text-xl font-semibold">
            Remove member
          </DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">
          Remove{" "}
          <span className="text-foreground font-medium">
            {removeTarget?.user_name}
          </span>{" "}
          from the organization? They lose access to your infrastructures.
          Their account is deleted only if this was their last organization.
        </p>
        <div className="mt-2 flex justify-end gap-2">
          <Button variant="outline" onClick={() => setRemoveTarget(null)}>
            Cancel
          </Button>
          <Button
            variant="destructive"
            onClick={doRemove}
            disabled={removing}
            className="gap-1.5"
          >
            <Trash2 className="size-3.5" aria-hidden="true" />
            {removing ? "Removing…" : "Remove"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
