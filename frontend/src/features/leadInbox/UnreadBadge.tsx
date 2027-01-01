import { Box } from "@mui/material";

const RED = "#D32F2F";

/** Red count pill. Renders nothing at zero, so menu labels are unchanged when there is nothing unread. */
export function UnreadBadge({ count }: { count: number }) {
  if (count <= 0) return null;
  return (
    <Box
      component="span"
      role="status"
      aria-label={`${count} unread ${count === 1 ? "lead" : "leads"}`}
      sx={{
        ml: 1, px: 0.75, minWidth: 20, height: 20, borderRadius: 10, display: "inline-flex", alignItems: "center",
        justifyContent: "center", bgcolor: RED, color: "#FFFFFF", fontSize: "0.75rem", fontWeight: 700, lineHeight: 1,
      }}
    >
      {count > 99 ? "99+" : count}
    </Box>
  );
}

/** Marker on one unread lead row. */
export function UnreadMark() {
  return (
    <Box
      component="span"
      aria-label="Unread lead"
      role="img"
      sx={{ display: "inline-block", width: 9, height: 9, mr: 0.75, borderRadius: "50%", bgcolor: RED }}
    />
  );
}
