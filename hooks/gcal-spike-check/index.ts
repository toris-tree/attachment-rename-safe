import { z } from "zod";

export const hook = {
  name: "gcal-spike-check",
  on: "system:event",
  schema: z.object({
    text: z.string().optional(),
  }),
  handler: async (ctx: any, event: any) => {
    const text = event?.text || event?.payload || "";
    if (text !== "GCAL_SPIKE_CHECK") return;

    await ctx.exec({
      cwd: "/home/node/.openclaw/workspace",
      command: ["/home/node/.openclaw/workspace/scripts/gcal_spike_check.sh"],
    });
  },
};
