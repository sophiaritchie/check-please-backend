"""The optional one-off note line in the grain texts (e.g. a Christmas message)."""
from pricing.render import (BASIS_DELIVERED, CustomerText, PriceGroup, PriceLine, PriceSub,
                            block_rows)

def test_special_note_sits_above_opt_out_and_is_optional():
    import grain_weekly
    from pricing.render import OPT_OUT, render_text_sheet
    note = "Wishing you all a very Merry and safe Christmas from the Check Please team"
    ct = CustomerText("414520326", "X", "Contact", "Jo Farmer", "addr", "23-Dec-26",
                      groups=[PriceGroup(None, [PriceSub(BASIS_DELIVERED,
                              [PriceLine("Wheat - SFW1", 376, "+0")])])])
    plain = [r[0] for r in block_rows(ct)]
    noted = [r[0] for r in block_rows(ct, note)]
    assert note not in plain
    i = noted.index(note)
    assert noted[i + 1] == "" and noted[i + 2] == OPT_OUT
    assert noted[:i] + noted[i + 2:] == plain          # only the note + one blank added
    assert render_text_sheet([ct]) == render_text_sheet([ct], None) == render_text_sheet([ct], "")
    # the queue step turns it into one message that carries the note
    msgs, errs = grain_weekly.blocks_to_messages(render_text_sheet([ct, ct], note))
    assert not errs and len(msgs) == 2 and all(note in m["text"] for m in msgs)
