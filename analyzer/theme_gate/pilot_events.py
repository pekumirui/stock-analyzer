from datetime import date

from events import Window, print_events

PILOT = Window(date(2026, 6, 1), date(2026, 6, 30))

if __name__ == "__main__":
    print_events(PILOT)
