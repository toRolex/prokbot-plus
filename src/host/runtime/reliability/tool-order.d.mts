export function recordToolCallOrder(
  calls: readonly { toolCallId: string; toolName: string }[],
): (id: string) => void;
