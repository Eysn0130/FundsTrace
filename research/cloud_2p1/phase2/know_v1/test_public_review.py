"""Negative controls for the historical aggregate reader. Only in-memory published copies change."""
import unittest

from . import public_review as review


class PublicEvidence(unittest.TestCase):
    def reject(self,section,receipt,changes):
        for path,value in changes:
            with self.subTest(summary=receipt,field=path):
                applied = []

                def edited(name,*,pin=review.PLAN):
                    data = review.receipt(name,pin=pin)
                    if name==receipt:
                        target = data
                        for step in path[:-1]:
                            target = target[step]
                        last = path[-1]
                        self.assertTrue(type(target[last]) is not type(value) or target[last]!=value)
                        target[last] = value
                        applied.append(True)
                    return data

                with self.assertRaisesRegex(ValueError,"inconsistent public evidence"):
                    section(edited)
                self.assertEqual([True],applied)

    def test_scope(self):
        self.reject(review.original,"route_positions",[(("canonical",),"0"*64)])
        self.reject(review.original,"unit_exposure",[
            (("counts","unknown_unit_in_CNY"),0),(("all_currency_bindings_proven",),True)])
        self.reject(review.original,"physical_tools",[
            (("positions",0,"first_difference"),16),(("positions",2,"selected"),3)])
        self.reject(review.original,"exposure",[
            (("priority","with_prior"),0),(("census","missing_only"),16)])

    def test_authority(self):
        self.reject(review.public_review,"attempt_checks",[
            (("observations",0,"runtime","verified"),False),
            (("observations",0,"business","verified"),None),
            (("observations",0,"measured_financial_write"),False),
            (("observations",0,"recorded_adoptions"),False),
            (("observations",0,"arm"),"single"),
            (("observations",0,"request_sha256"),"0"*64),
            (("observations",0,"tools"),7),
            (("observations",0,"proof"),False),
            (("observations",3,"proof"),None)])
        self.reject(review.public_review,"peer_reproduction",[(("execution",),True)])
        self.reject(review.public_review,"runtime_decision",[(("disposition",),"selected")])

    def test_interruption(self):
        self.reject(review.interrupted,"incident_totals",[
            (("domains","issuer","application","single_gains"),1),
            (("domains","window","application","cold_empty"),23),
            (("incorrect_adoptions",),0),(("genuine_unknowns",),0)])
        self.reject(review.interrupted,"posting_diagnosis",[
            (("by_arm","two","issuer","v1_refused"),0)])
        self.reject(review.interrupted,"native_incident_transport",[
            (("measured_model_adoptions",),0),(("score",),0),(("totals","interrupted"),0)])
        self.reject(review.interrupted,"native_limit_checks",[(("written","decision"),1801)])

    def test_followups(self):
        self.reject(review.separate_studies,"review",[(("independent_maintainer_signature",),True)])
        self.reject(review.separate_studies,"registry_controls",[(("checks",),[])])
        self.reject(review.separate_studies,"semantic_live",[(("model_delivery",),True)])
        self.reject(review.separate_studies,"transfer_checks",[(("unseen",),True)])
        self.reject(review.separate_studies,"transfer_metrics",[
            (("by_domain","issuer","safe_withholds"),5),(("by_domain","window","model_writes"),1)])
        self.reject(review.separate_studies,"flag_metrics",[(("counts","cold_empty"),9)])
        self.reject(review.separate_studies,"currency_metrics",[(("counts","excluded"),0)])
        self.reject(review.opening,"opening_ungraded",[(("score",),0),(("receipts",),79)])
        self.reject(review.opening,"opening_literal",[
            (("reference_opened",),True),(("verified_correct",),6),
            (("counts","movements"),185),(("gross_by_currency","CNY"),"44487.94")])
        self.reject(review.boundary,"dual_new_metrics",[
            (("counts","withdrawals"),0),(("counts","movements"),0),
            (("counts","wrong_totals"),1),(("model_write_credit",),1),
            (("final_empty",),11),(("passed",),1),(("gross_by_currency","USD"),0)])
