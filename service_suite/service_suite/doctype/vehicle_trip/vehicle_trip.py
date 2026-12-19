import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate, now_datetime


class VehicleTrip(Document):
	def validate(self):
		self.vehicle_no = (self.vehicle_no or "").strip().upper()
		self.validate_odometer()
		self.validate_photos()
		self.set_times()
		self.set_distance_and_amount()
		self.set_status()

	def validate_odometer(self):
		if self.end_odometer and flt(self.end_odometer) < flt(self.start_odometer):
			frappe.throw(
				_("End odometer ({0}) cannot be less than start odometer ({1})").format(
					self.end_odometer, self.start_odometer
				)
			)

	def validate_photos(self):
		"""Every odometer reading comes with its photo. Readings saved without one before this rule stay."""
		if self._needs_photo("start_odometer", "start_odometer_photo"):
			frappe.throw(_("A photo of the start odometer is required."))
		if self.end_odometer and self._needs_photo("end_odometer", "end_odometer_photo"):
			frappe.throw(_("A photo of the end odometer is required."))

	def _needs_photo(self, reading: str, photo: str) -> bool:
		if self.get(photo):
			return False
		before = self.get_doc_before_save()
		return bool(not before or before.get(photo) or flt(before.get(reading)) != flt(self.get(reading)))

	def set_times(self):
		"""Now, as in the app, unless typed. A trip entered after it ended keeps them empty."""
		before = self.get_doc_before_save()
		if not before and not self.end_odometer:
			if not self.start_time and getdate(self.trip_date) == getdate():
				self.start_time = now_datetime()
		elif before and self.end_odometer and not before.end_odometer and not self.end_time:
			self.end_time = now_datetime()

	def set_distance_and_amount(self):
		self.distance_km = flt(self.end_odometer) - flt(self.start_odometer) if self.end_odometer else 0
		self.amount = flt(self.distance_km * flt(self.rate_per_km), self.precision("amount"))

	def set_status(self):
		if self.status == "Cancelled":
			return
		self.status = "Completed" if self.end_odometer else "Started"
