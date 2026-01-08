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
CALENDAR_NAME = os.getenv("ICLOUD_CALENDAR_NAME")

# Connect once and reuse
# Try international iCloud server first, fallback to China if needed
try:
    _client = DAVClient(
        url="https://caldav.icloud.com/",  # International server
        username=APPLE_ID,
        password=APP_PWD,
    )
    # Test connection
    _principal = _client.principal()
    print("Connected to international iCloud server")
except Exception as e:
    print(f"International server failed: {e}")
    # Fallback to China server
    _client = DAVClient(
        url="https://caldav.icloud.com.cn/",  # China server
        username=APPLE_ID,
        password=APP_PWD,
    )
    print("Using China iCloud server")
_principal = _client.principal()
_calendars = _principal.calendars()

# Find the calendar, or fall back to the first calendar
_default_cal = None
for cal in _calendars:
    props = cal.get_properties([dav.DisplayName()])
    cal_name = str(props.get("{DAV:}displayname", "")) if props else ""
    if cal_name == CALENDAR_NAME:
        _default_cal = cal
        break

if _default_cal is None:
    _default_cal = _calendars[0]  # fallback to first calendar

mcp = FastMCP("icloud-calendar")


@mcp.tool()
def list_events(days_ahead: int = 7) -> list[dict]:
    """
    Return events in the next N days from *all* calendars.
    Includes day of week and readable date formats to help with date understanding.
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
                    start_dt = component.decoded("dtstart")
                    end_dt = component.decoded("dtend") if component.get("dtend") else None
                    
                    # Convert to datetime if it's a date object
                    if hasattr(start_dt, 'date') and not hasattr(start_dt, 'hour'):
                        # It's a date object, convert to datetime
                        start_dt = datetime.combine(start_dt, datetime.min.time()).replace(tzinfo=timezone.utc)
                    
                    # Format dates with day of week
                    start_str = start_dt.strftime("%Y-%m-%d %H:%M") if hasattr(start_dt, 'hour') else str(start_dt)
                    day_of_week = start_dt.strftime("%A") if hasattr(start_dt, 'strftime') else ""
                    readable_date = start_dt.strftime("%B %d, %Y (%A)") if hasattr(start_dt, 'strftime') else str(start_dt)
                    
                    out.append({
                        "calendar": cal_name,
                        "uid": str(component.get("uid")),
                        "summary": str(component.get("summary")),
                        "start": start_str,
                        "end": str(end_dt) if end_dt else None,
                        "day_of_week": day_of_week,
                        "readable_date": readable_date,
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
    if _default_cal is None:
        raise ValueError("No calendar available. Please check your iCloud calendar configuration.")
    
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
def delete_event(uid: str) -> str:
    """
    Delete an event by its UID from all calendars.
    Returns success message or error if event not found.
    """
    import sys
    
    for cal in _calendars:
        try:
            props = cal.get_properties([dav.DisplayName()])
            cal_name = str(props.get("{DAV:}displayname", "Unnamed")) if props else "Unnamed"
            
            # Search for events in this calendar
            events = cal.date_search(start=datetime.now(timezone.utc) - timedelta(days=365), 
                                   end=datetime.now(timezone.utc) + timedelta(days=365))
            
            for ev in events:
                ics = ICal.from_ical(ev.data)
                for component in ics.walk("VEVENT"):
                    event_uid = str(component.get("uid"))
                    if event_uid == uid:
                        # Found the event, delete it
                        print(f"DEBUG: Found event with UID {uid} in calendar {cal_name}", file=sys.stderr)
                        ev.delete()
                        return f"Successfully deleted event with UID '{uid}' from calendar '{cal_name}'"
                        
        except Exception as e:
            print(f"DEBUG: Error searching calendar {cal_name}: {e}", file=sys.stderr)
            continue
    
    return f"Event with UID '{uid}' not found in any calendar"


@mcp.tool()
def delete_event_by_summary_and_date(summary: str, date_str: str) -> str:
    """
    Delete an event by its summary (title) and date.
    date_str should be in format 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM'.
    Returns success message or error if event not found.
    """
    import sys
    from datetime import datetime
    
    # Parse the target date
    try:
        if len(date_str) == 10:  # YYYY-MM-DD format
            target_date = datetime.strptime(date_str, "%Y-%m-%d").date()
            match_date_only = True
        else:  # YYYY-MM-DD HH:MM format
            target_datetime = datetime.strptime(date_str, "%Y-%m-%d %H:%M")
            match_date_only = False
    except ValueError:
        return f"Invalid date format. Use 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM'"
    
    for cal in _calendars:
        try:
            props = cal.get_properties([dav.DisplayName()])
            cal_name = str(props.get("{DAV:}displayname", "Unnamed")) if props else "Unnamed"
            
            # Search for events in this calendar
            events = cal.date_search(start=datetime.now(timezone.utc) - timedelta(days=365), 
                                   end=datetime.now(timezone.utc) + timedelta(days=365))
            
            for ev in events:
                ics = ICal.from_ical(ev.data)
                for component in ics.walk("VEVENT"):
                    event_summary = str(component.get("summary", ""))
                    event_uid = str(component.get("uid"))
                    start_dt = component.decoded("dtstart")
                    
                    # Convert to datetime if it's a date object
                    if hasattr(start_dt, 'date') and not hasattr(start_dt, 'hour'):
                        start_dt = datetime.combine(start_dt, datetime.min.time()).replace(tzinfo=timezone.utc)
                    
                    # Check if summary matches (case insensitive, partial match)
                    if summary.lower() in event_summary.lower():
                        # Check if date matches
                        event_matches = False
                        if match_date_only:
                            if hasattr(start_dt, 'date'):
                                event_matches = start_dt.date() == target_date
                            else:
                                event_matches = start_dt == target_date
                        else:
                            if hasattr(start_dt, 'hour'):
                                # Compare datetime (ignore timezone for simplicity)
                                event_matches = (start_dt.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M") == 
                                               target_datetime.strftime("%Y-%m-%d %H:%M"))
                        
                        if event_matches:
                            print(f"DEBUG: Found matching event '{event_summary}' with UID {event_uid}", file=sys.stderr)
                            ev.delete()
                            return f"Successfully deleted event '{event_summary}' from calendar '{cal_name}'"
                        
        except Exception as e:
            print(f"DEBUG: Error searching calendar {cal_name}: {e}", file=sys.stderr)
            continue
    
    return f"Event with summary containing '{summary}' on date '{date_str}' not found"


@mcp.tool()
def update_event(uid: str, summary: str = None, start_iso: str = None, end_iso: str = None, 
                location: str = None, description: str = None, add_reminder_days: int = None) -> str:
    """
    Update an existing event by its UID.
    add_reminder_days: Add a reminder N days before the event (e.g., 1 for 1 day before).
    Only provided parameters will be updated, others remain unchanged.
    """
    import sys
    from icalendar import vDDDTypes, Alarm
    
    for cal in _calendars:
        try:
            props = cal.get_properties([dav.DisplayName()])
            cal_name = str(props.get("{DAV:}displayname", "Unnamed")) if props else "Unnamed"
            
            # Search for events in this calendar
            events = cal.date_search(start=datetime.now(timezone.utc) - timedelta(days=365), 
                                   end=datetime.now(timezone.utc) + timedelta(days=365))
            
            for ev in events:
                ics = ICal.from_ical(ev.data)
                for component in ics.walk("VEVENT"):
                    event_uid = str(component.get("uid"))
                    if event_uid == uid:
                        print(f"DEBUG: Found event with UID {uid} in calendar {cal_name}", file=sys.stderr)
                        
                        # Update fields if provided
                        if summary is not None:
                            component['summary'] = summary
                        if start_iso is not None:
                            component['dtstart'] = vDDDTypes.from_ical(start_iso)
                        if end_iso is not None:
                            component['dtend'] = vDDDTypes.from_ical(end_iso)
                        if location is not None:
                            component['location'] = location
                        if description is not None:
                            component['description'] = description
                            
                        # Add reminder if requested
                        if add_reminder_days is not None:
                            # Remove existing alarms first
                            for subcomponent in list(component.subcomponents):
                                if subcomponent.name == "VALARM":
                                    component.subcomponents.remove(subcomponent)
                            
                            # Add new alarm
                            alarm = Alarm()
                            alarm.add('action', 'DISPLAY')
                            alarm.add('description', f'Reminder: {component.get("summary", "Event")}')
                            alarm.add('trigger', timedelta(days=-add_reminder_days))
                            component.add_component(alarm)
                            print(f"DEBUG: Added {add_reminder_days}-day reminder to event", file=sys.stderr)
                        
                        # Save the updated event
                        ev.data = ics.to_ical()
                        ev.save()
                        
                        updates = []
                        if summary: updates.append(f"summary='{summary}'")
                        if start_iso: updates.append(f"start='{start_iso}'")
                        if end_iso: updates.append(f"end='{end_iso}'")
                        if location: updates.append(f"location='{location}'")
                        if description: updates.append(f"description='{description}'")
                        if add_reminder_days: updates.append(f"reminder={add_reminder_days} days before")
                        
                        return f"Successfully updated event '{component.get('summary')}' in calendar '{cal_name}'. Updates: {', '.join(updates)}"
                        
        except Exception as e:
            print(f"DEBUG: Error updating event in calendar {cal_name}: {e}", file=sys.stderr)
            continue
    
    return f"Event with UID '{uid}' not found in any calendar"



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
            "url": str(c.url),
            "readonly": False,
        })
    return out


if __name__ == "__main__":
    import sys
    print("icloud-calendar MCP server running...", file=sys.stderr)
    mcp.run()
