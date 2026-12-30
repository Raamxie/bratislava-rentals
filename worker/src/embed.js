// Build the Discord forum post (thread name, content, embed) from a listing
// record in data/listings.json. Pure functions, no fetch/env access, so they
// are unit-testable with `node --test`.

export function formatEur(value) {
  if (value === null || value === undefined) return "?";
  return `€${Number(Number(value).toFixed(2)).toString()}`;
}

export function availText(listing) {
  if (listing.available_immediately) return "Available now";
  if (listing.available_from) return `From ${listing.available_from}`;
  return "Availability unknown";
}

export function furnishedText(listing) {
  if (listing.furnished === true) return "Furnished";
  if (listing.furnished === false) return "Unfurnished";
  return "Furnished ?";
}

export function amenities(listing) {
  const out = [];
  if (listing.balcony) out.push("Balcony");
  if (listing.elevator) out.push("Elevator");
  if (listing.parking) out.push("Parking");
  return out;
}

function truncate(text, max) {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

export function buildEmbed(listing) {
  const fields = [
    { name: "Price", value: listing.price != null ? `${formatEur(listing.price)}/mo` : "?", inline: true },
  ];
  if (listing.total_price != null) {
    fields.push({ name: "All-in", value: formatEur(listing.total_price), inline: true });
  }
  if (listing.services != null) {
    fields.push({ name: "Utilities", value: formatEur(listing.services), inline: true });
  }
  if (listing.district) fields.push({ name: "District", value: listing.district, inline: true });
  if (listing.layout_raw) fields.push({ name: "Layout", value: listing.layout_raw, inline: true });
  else if (listing.rooms != null) fields.push({ name: "Rooms", value: String(listing.rooms), inline: true });
  if (listing.area != null) fields.push({ name: "Area", value: `${Number(Number(listing.area).toFixed(2)).toString()} m²`, inline: true });
  if (listing.category) fields.push({ name: "Category", value: listing.category, inline: true });
  fields.push({ name: "Available", value: availText(listing), inline: true });
  fields.push({ name: "Furnished", value: furnishedText(listing), inline: true });
  const amen = amenities(listing);
  if (amen.length) fields.push({ name: "Amenities", value: amen.join(", "), inline: true });
  if (listing.reasons && listing.reasons.length) {
    fields.push({ name: "Why it matches", value: listing.reasons.slice(0, 4).join(" • "), inline: false });
  }

  const summary = [
    listing.layout_raw,
    listing.district,
    listing.area != null ? `${Number(Number(listing.area).toFixed(2)).toString()} m²` : null,
    availText(listing),
  ].filter(Boolean).join(" • ");

  const embed = {
    title: truncate(listing.title || "Listing", 256),
    url: listing.url,
    color: 0x2e7d32,
    fields: fields.slice(0, 25).map((f) => ({ ...f, value: truncate(String(f.value), 1024) })),
    footer: {
      text: `Score ${listing.score ?? 0} • ${listing.source || "?"}${listing.first_seen ? ` • First seen ${listing.first_seen}` : ""}`,
    },
  };
  if (summary) embed.description = truncate(summary, 4096);
  if (listing.image_url) embed.image = { url: listing.image_url };
  return embed;
}

export function buildContent(listing) {
  const lines = [];
  lines.push(`**${listing.title || "Listing"}**`);
  if (listing.price != null) {
    let line = `Price: ${formatEur(listing.price)}/mo`;
    if (listing.total_price != null) line += ` • All-in: ${formatEur(listing.total_price)}/mo`;
    if (listing.services != null) line += ` (incl. ${formatEur(listing.services)} utilities)`;
    lines.push(line);
  } else if (listing.total_price != null) {
    lines.push(`All-in: ${formatEur(listing.total_price)}/mo`);
  }
  const where = [listing.district, listing.layout_raw, listing.area != null ? `${Number(Number(listing.area).toFixed(2)).toString()} m²` : null, listing.category].filter(Boolean).join(" • ");
  if (where) lines.push(where);
  lines.push(`Availability: ${availText(listing)}`);
  const extra = [furnishedText(listing), ...amenities(listing)];
  if (extra.length) lines.push(extra.join(" • "));
  const meta = [`Score ${listing.score ?? 0}`, `Source: ${listing.source || "?"}`];
  if (listing.first_seen) meta.push(`First seen ${listing.first_seen}`);
  if (listing.posted_at) meta.push(`Posted ${listing.posted_at}`);
  lines.push(meta.join(" • "));
  lines.push(listing.url);
  return truncate(lines.join("\n"), 2000);
}

export function buildForumPost(listing) {
  const name = truncate((listing.title || `${listing.district || listing.source || "Listing"} listing`).trim(), 100);
  return { name: name || "Listing", content: buildContent(listing), embed: buildEmbed(listing) };
}
