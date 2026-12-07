# Pin the tests to the shipped Wisconsin example so a local config/shop.json can't change results.
import os

os.environ["POS_CONFIG"] = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                        "config", "shop.example.json")
