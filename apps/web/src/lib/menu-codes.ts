/**
 * Allergen + dietary codes accepted by the menu module (modules/menu/domain/rules.py).
 * The API exposes no endpoint listing them yet, so they are mirrored here; the server
 * rejects unknown codes (422 INVALID_CODES), so drift fails loudly rather than silently.
 */
export const ALLERGENS: Record<string, string> = {
  celery: "Celery",
  crustaceans: "Crustaceans",
  eggs: "Eggs",
  fish: "Fish",
  gluten: "Gluten",
  lupin: "Lupin",
  milk: "Milk",
  molluscs: "Molluscs",
  mustard: "Mustard",
  peanuts: "Peanuts",
  sesame: "Sesame",
  soybeans: "Soybeans",
  sulphites: "Sulphites",
  tree_nuts: "Tree nuts",
};

export const DIETARY: Record<string, string> = {
  vegetarian: "Vegetarian",
  vegan: "Vegan",
  halal: "Halal",
  kosher: "Kosher",
  gluten_free: "Gluten-free",
  dairy_free: "Dairy-free",
  nut_free: "Nut-free",
  spicy: "Spicy",
};

export const allergenLabel = (c: string) => ALLERGENS[c] ?? c;
export const dietaryLabel = (c: string) => DIETARY[c] ?? c;
