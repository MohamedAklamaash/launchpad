from rest_framework import serializers


class CheckoutRequestSerializer(serializers.Serializer):
    amount = serializers.IntegerField(help_text="Amount in cents, e.g. 2000 = $20.00")
    infrastructure_id = serializers.UUIDField(help_text="Infrastructure this payment is for")


class CheckoutResponseSerializer(serializers.Serializer):
    checkout_url = serializers.CharField(help_text="Stripe-hosted checkout URL — redirect the user here")
    session_id = serializers.CharField(help_text="Stripe Checkout Session ID, e.g. cs_test_a1B2...")


class ProcessPaymentRequestSerializer(serializers.Serializer):
    amount = serializers.IntegerField(help_text="Amount in cents, e.g. 2000 = $20.00")
    payment_method_id = serializers.CharField(help_text="Stripe PaymentMethod ID, e.g. pm_card_visa")
    infrastructure_id = serializers.UUIDField(help_text="Infrastructure this payment is for")


class ProcessPaymentResponseSerializer(serializers.Serializer):
    success = serializers.BooleanField()
    payment_intent_id = serializers.CharField(help_text="Stripe PaymentIntent ID, e.g. pi_3OqX...")
    status = serializers.CharField(help_text="Stripe payment status, e.g. succeeded")


class ErrorSerializer(serializers.Serializer):
    error = serializers.CharField()
