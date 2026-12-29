// The 14 allergens of EU 1169/2011 in Estonian: code, word, examples. The same words on the goods, the offer and the kitchen sheet.
export const ALLERGENS = [['gluten', 'gluteen', 'nisu, rukis, oder, kaer'], ['crustaceans', 'koorikloomad', 'krevett, krabi, vähk'], ['eggs', 'munad'], ['fish', 'kala'],
  ['peanuts', 'maapähklid'], ['soy', 'soja'], ['milk', 'piim', 'ka laktoos'], ['nuts', 'pähklid', 'mandel, sarapuupähkel, india pähkel'], ['celery', 'seller'],
  ['mustard', 'sinep'], ['sesame', 'seesamiseemned'], ['sulphites', 'sulfitid', 'vein, kuivatatud puuvili'], ['lupin', 'lupiin'], ['molluscs', 'molluskid', 'rannakarp, kalmaar']];
export const allergen = (code) => ALLERGENS.find(([c]) => c === code)[1];
