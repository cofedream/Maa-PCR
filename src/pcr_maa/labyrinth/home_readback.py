"""Only read an idle Labyrinth home card and its displayed ticket count."""
import re

from .scene import _primitive


_TICKETS = re.compile(r'(\d{1,3})\s*[/／]\s*(\d{1,3})')


def _ticket_amount(word):
    match = _TICKETS.fullmatch(word.strip()) if isinstance(word, str) else None
    if match is None:
        return None
    count, capacity = map(int, match.groups())
    return count if 0 <= count <= capacity and capacity > 0 else None


def _home_card(context, image):
    def hit(name):
        detail = context.run_recognition(name, image)
        return detail is not None and detail.hit is True

    counter = _primitive(context.run_recognition('LabyScreenEntryTicketCount', image), 'ticket_count')
    tickets = _ticket_amount(counter['text']) if counter else None
    active = hit('LabyClientActiveRunBadge')
    idle = hit('LabyScreenEntryIdleCard')
    return dict(scene='labyrinth_home', tickets=tickets, ticket_count=tickets,
                run_active=(active if active != idle else None))


def _lit_home_panels(image):
    # Native NCC and readable text can survive a dimmed modal background.
    # Require the lit title and Tasks panels on opposite sides of the card.
    for patch, coverage in ((image[:80, 70:320], .06), (image[290:385, 1000:1230], .30)):
        if float((patch.min(axis=2) >= 200).mean()) < coverage:
            return False
    return True


def settlement_home(context, image, read):
    if not _lit_home_panels(image):
        return None
    for key in ('DAWN_START_STANDARD', 'DAWN_TICKET_LABEL_STANDARD'):
        anchor = read(key)
        if anchor is None or anchor['score'] < .90:
            return None
    page = context.run_recognition('LabyHomeObserved', image)
    if page is None or page.hit is not True:
        return None
    card = _home_card(context, image)
    if card['run_active'] is False and card['ticket_count'] is not None:
        return card
    return None
