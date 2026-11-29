frappe.listview_settings["Dictation Task"] = {
	get_indicator(doc) {
		const colors = {
			Queued: "gray", Processing: "blue", "Needs Input": "orange", "Needs Review": "orange",
			"Not Available": "gray", Failed: "red", Done: "green", Discarded: "gray",
		};
		return [__(doc.status), colors[doc.status], `status,=,${doc.status}`];
	},
};
