import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class VehicleTrip(Document):
	def validate(self):
		self.validate_odometer()
		self.set_distance_and_amount()
		self.set_status()

	def validate_odometer(self):
		if self.end_odometer and flt(self.end_odometer) < flt(self.start_odometer):
			frappe.throw(
				_("End odometer ({0}) cannot be less than start odometer ({1})").format(
					self.end_odometer, self.start_odometer
				)
			)

	def set_distance_and_amount(self):
		self.distance_km = flt(self.end_odometer) - flt(self.start_odometer) if self.end_odometer else 0
		self.amount = flt(self.distance_km * flt(self.rate_per_km), self.precision("amount"))

	def set_status(self):
		if self.status == "Cancelled":
			return
		self.status = "Completed" if self.end_odometer else "Started"
