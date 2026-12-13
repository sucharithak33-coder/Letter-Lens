from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand

# One fictional account per role a GP practice has around its post. The groups name the job; the
# routed inboxes they work (safeguarding, pharmacy...) are open to every signed-in member of staff.
STAFF = [
    ("reception", "Rita", "Reception", "Reception / admin"),
    ("gp", "Dr Gareth", "Mistry", "GP"),
    ("safeguarding", "Sam", "Lead", "Safeguarding lead"),
    ("pharmacist", "Priya", "Pharmacist", "Pharmacist"),
    ("nurse", "Nina", "Nurse", "Practice nurse"),
    ("manager", "Mo", "Manager", "Practice manager"),
]


class Command(BaseCommand):
    help = "Create fictional staff accounts, one per role, all with the same development password."

    def add_arguments(self, parser):
        parser.add_argument("--password", default="letterlens-demo")

    def handle(self, *args, **opts):
        for username, first, last, role in STAFF:
            group, _ = Group.objects.get_or_create(name=role)
            user, created = User.objects.get_or_create(username=username, defaults={"first_name": first, "last_name": last})
            if created:
                user.set_password(opts["password"])
                # Only the practice manager administers the system.
                user.is_staff = user.is_superuser = username == "manager"
                user.save()
            user.groups.add(group)
            self.stdout.write(f"  {username:<13} {role}{'' if created else '  (already existed)'}")
        self.stdout.write(self.style.SUCCESS(f"Staff accounts ready. Password for new accounts: {opts['password']}"))
