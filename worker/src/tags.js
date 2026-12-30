// Forum tag mapping, resolved by tag *name* against the channel's live
// available_tags at post time. Missing tags are skipped silently, so a
// channel with only some of the tags (e.g. the test channel) still works.

const LAYOUT_TAGS = { primary: "Primary", fallback: "Fallback", unknown: "Layout ?" };
const SOURCE_TAGS = {
  nehnutelnosti: "nehnutelnosti",
  bazos: "bazos",
  reality: "reality",
  facebook_group: "facebook",
  facebook_marketplace: "facebook",
};

// Priority order: district -> layout -> availability -> furnished -> source.
// Discord allows at most 5 applied_tags per post.
export function desiredTagNames(listing) {
  const names = [];
  if (listing.district) names.push(listing.district);
  if (LAYOUT_TAGS[listing.layout_class]) names.push(LAYOUT_TAGS[listing.layout_class]);
  if (listing.available_immediately) names.push("Available now");
  if (listing.furnished === true) names.push("Furnished");
  else if (listing.furnished === false) names.push("Unfurnished");
  if (SOURCE_TAGS[listing.source]) names.push(SOURCE_TAGS[listing.source]);
  return [...new Set(names)].slice(0, 5);
}

export function resolveTagIds(availableTags, desiredNames) {
  const byName = new Map((availableTags || []).map((tag) => [tag.name, tag.id]));
  return desiredNames.map((name) => byName.get(name)).filter(Boolean);
}
