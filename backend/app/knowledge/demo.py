"""Sample answers for the demo business. Also the fixture the search tests are tuned on.

Fictional policies: never copy these into a real client's knowledge base.
"""

from typing import Any

DEMO_FAQS: list[dict[str, Any]] = [
    {
        "title": "Do I need to be home for the visit?",
        "category": "faq",
        "content": "Yes. An adult over 18 needs to be at the property for the whole visit, "
        "and the engineer needs clear access to the boiler and the gas meter.",
    },
    {
        "title": "What warranty do you give on repairs?",
        "category": "warranty",
        "content": "Our repair work is guaranteed for 12 months. Parts carry the "
        "manufacturer's warranty. New boilers come with the manufacturer's warranty, which "
        "stays valid as long as the boiler is serviced every year.",
    },
    {
        "title": "How can I pay?",
        "category": "policy",
        "content": "We take debit and credit cards and bank transfer. Payment is due when "
        "the job is finished. Monthly finance is available on new boiler installations, "
        "subject to status.",
    },
    {
        "title": "Cancelling or changing an appointment",
        "category": "policy",
        "content": "Please give us at least 24 hours' notice to cancel or move an "
        "appointment, so we can offer the slot to someone else. Call the office and the "
        "team will rearrange it.",
    },
    {
        "title": "Which boiler brands do you work on?",
        "category": "service_info",
        "content": "We service and repair all major brands, including Worcester Bosch, "
        "Vaillant, Ideal, Baxi and Viessmann. We fit Worcester Bosch and Vaillant boilers.",
    },
    {
        "title": "Do you do landlord gas safety certificates?",
        "category": "service_info",
        "content": "Yes. We carry out landlord gas safety checks and issue the CP12 "
        "certificate on the day. We can remind you each year when it's due.",
    },
    {
        "title": "Bleeding radiators and cold spots",
        "category": "faq",
        "content": "If radiators are cold at the top, they usually need bleeding to let "
        "trapped air out. If they're cold at the bottom or stay cold after bleeding, an "
        "engineer can check the system and may recommend a power flush.",
    },
    {
        "title": "What time will the engineer arrive?",
        "category": "faq",
        "content": "Visits are booked for a start time, and the engineer aims to arrive "
        "within an hour of it. The office will call you if they are running late.",
    },
]
