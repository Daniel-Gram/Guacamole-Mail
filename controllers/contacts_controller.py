"""Connects the contacts page and the contact form to the contacts table."""

from typing import List, Optional

from PySide6.QtCore import QObject, Signal

from models.contacts import Contact, validate
from SQL.database import create_contact, delete_contact, get_contact, get_contacts, update_contact
from views.contact_dialog import ContactDialog


class ContactsController(QObject):
    compose_to = Signal(str)  # "Name <email>": open a new mail to this contact
    status = Signal(str)      # Short message for the status bar

    def __init__(self, page, parent_window=None):
        super().__init__(parent_window)
        self.page = page
        self.parent_window = parent_window
        self.contacts: List[Contact] = []
        self.query = ""
        self.selected_id: Optional[int] = None

        page.search_changed.connect(self.search)
        page.selection_changed.connect(self.show_selected)
        page.new_requested.connect(lambda: self.add_contact())
        page.edit_requested.connect(self.edit_selected)
        page.delete_requested.connect(self.delete_selected)
        page.compose_requested.connect(self.compose_selected)
        page.menu_requested.connect(self.open_menu)

    # --- List --------------------------------------------------------------
    def reload(self):
        try:
            self.contacts = [Contact.from_row(row) for row in get_contacts()]
        except Exception as exc:
            self.status.emit(f"Could not load contacts: {exc}")
            self.contacts = []
        self.refresh()

    def visible(self) -> List[Contact]:
        return [c for c in self.contacts if c.matches(self.query)]

    def refresh(self):
        visible = self.visible()
        self.page.show_contacts(visible, self.selected_id)
        self.show_selected()

    def search(self, text):
        self.query = text
        self.refresh()

    def clear(self):
        """After logging out."""
        self.contacts, self.query, self.selected_id = [], "", None
        self.page.clear_search()
        self.refresh()

    def _selected(self) -> Optional[Contact]:
        visible = self.visible()
        row = self.page.selected_row()
        return visible[row] if row is not None and 0 <= row < len(visible) else None

    def show_selected(self):
        contact = self._selected()
        if contact is None:
            self.selected_id = None
            if self.contacts and self.visible():
                self.page.show_empty("Select a contact", "Pick someone from the list on the left.")
            elif self.contacts:
                self.page.show_empty("No matches", "Try a different search.")
            else:
                self.page.show_empty("No contacts yet", "Click “New contact” to add someone.")
            return
        self.selected_id = contact.id
        self.page.show_details(contact)

    # --- Create, edit, delete ------------------------------------------------
    def add_contact(self, name="", email="", phone="", notes=""):
        """Opens the form for a new contact (optionally pre-filled, e.g. from a mail). Returns its id or None."""
        dialog = ContactDialog(self.parent_window, "New contact")
        dialog.prefill(name, email, phone, notes)
        contact_id = self._run_dialog(dialog, lambda values: create_contact(*values))
        if contact_id is not None:
            self.selected_id = contact_id
            self.reload()
            self.status.emit("Contact saved.")
        return contact_id

    def edit_contact(self, contact_id):
        row = get_contact(contact_id)
        if row is None:
            self.status.emit("That contact no longer exists.")
            self.reload()
            return
        contact = Contact.from_row(row)
        dialog = ContactDialog(self.parent_window, "Edit contact")
        dialog.prefill(contact.name, contact.email, contact.phone, contact.notes)
        if self._run_dialog(dialog, lambda values: (update_contact(contact_id, *values), contact_id)[1]) is not None:
            self.selected_id = contact_id
            self.reload()
            self.status.emit("Contact saved.")

    def _run_dialog(self, dialog, save):
        """Shows the form until it is cancelled or saved without errors. Returns save()'s result or None."""
        try:
            while dialog.exec():
                values = dialog.values()
                error = validate(*values[:3])
                if error is None:
                    try:
                        return save(values)
                    except ValueError as exc:  # E.g. the email is already used by another contact
                        error = str(exc)
                    except Exception as exc:
                        error = f"Could not save the contact: {exc}"
                dialog.show_error(error)
            return None
        finally:
            dialog.deleteLater()

    def edit_selected(self):
        contact = self._selected()
        if contact is not None:
            self.edit_contact(contact.id)

    def delete_selected(self):
        contact = self._selected()
        if contact is None or not self.page.confirm_delete(contact):
            return
        try:
            delete_contact(contact.id)
        except Exception as exc:
            self.status.emit(f"Could not delete the contact: {exc}")
            return
        self.selected_id = None
        self.reload()
        self.status.emit("Contact deleted.")

    def compose_selected(self):
        contact = self._selected()
        if contact is not None and contact.email:
            self.compose_to.emit(contact.address)

    def open_menu(self, row, global_pos):
        visible = self.visible()
        if not 0 <= row < len(visible):
            return
        choice = self.page.show_contact_menu(global_pos, visible[row])
        if choice == "compose":
            self.compose_selected()
        elif choice == "edit":
            self.edit_selected()
        elif choice == "delete":
            self.delete_selected()
