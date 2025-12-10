import os
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv
from caldav import DAVClient
from caldav.elements import dav
from icalendar import Calendar as ICal, Event as ICalEvent
from fastmcp import FastMCP

load_dotenv()

APPLE_ID = os.getenv("ICLOUD_APPLE_ID")
APP_PWD  = os.getenv("ICLOUD_APP_PWD")

# Connect once and reuse
_client = DAVClient(
    url="https://caldav.icloud.com/",
    username=APPLE_ID,
    password=APP_PWD,
)
_principal = _client.principal()
_calendars = _principal.calendars()

# pick the first writable calendar for create_event
_default_cal = _calendars[0]

mcp = FastMCP("icloud-calendar")


@mcp.tool()
def list_events(days_ahead: int = 7) -> list[dict]:
    """
    Return events in the next N days from *all* calendars.
    """
    now = datetime.now(timezone.utc)
    end = now + timedelta(days=days_ahead)
    out = []

    for cal in _calendars:
        try:
            props = cal.get_properties([dav.DisplayName()])
            cal_name = str(props.get("{DAV:}displayname", "Unnamed")) if props else "Unnamed"

            events = cal.date_search(start=now, end=end)
            for ev in events:
                ics = ICal.from_ical(ev.data)
                for component in ics.walk("VEVENT"):
                    out.append({
                        "calendar": cal_name,
                        "uid": str(component.get("uid")),
                        "summary": str(component.get("summary")),
                        "start": str(component.decoded("dtstart")),
                        "end": str(component.decoded("dtend")) if component.get("dtend") else None,
                        "location": str(component.get("location")) if component.get("location") else None,
                        "description": str(component.get("description")) if component.get("description") else "",
                    })
        except Exception as e:
            print(f"Skipping calendar due to error: {e}")

    # sort by start time
    out.sort(key=lambda ev: ev["start"])
    return out


@mcp.tool()
def create_event(summary: str, start_iso: str, end_iso: str, location: str | None = None, description: str | None = None) -> str:
    """
    Create a new event in the default calendar.
    Automatically tags events as AI-created.
    """
    cal = ICal()
    cal.add("prodid", "-//MCP-iCloud//EN")
    cal.add("version", "2.0")

    ev = ICalEvent()
    ev.add("summary", f"AI - {summary}")  # Add AI prefix
    ev.add("dtstart", datetime.fromisoformat(start_iso))
    ev.add("dtend", datetime.fromisoformat(end_iso))

    # Add description tag
    desc = "Added by AI"
    if description:
        desc += f"\n\n{description}"
    ev.add("description", desc)

    if location:
        ev.add("location", location)

    cal.add_component(ev)
    _default_cal.add_event(cal.to_ical())

    return f"Created event '{summary}' (AI-tagged) in '{_default_cal.url}'"


@mcp.tool()
def list_calendars() -> list[dict]:
    """
    List all calendars with names and URLs.
    """
    out = []
    for c in _calendars:
        props = c.get_properties([dav.DisplayName()])
        out.append({
            "name": str(props.get("{DAV:}displayname", "Unnamed")) if props else "Unnamed",
            "url": c.url,
            "readonly": False,
        })
    return out


if __name__ == "__main__":
    import sys
    print("icloud-calendar MCP server running...", file=sys.stderr)
    mcp.run()
