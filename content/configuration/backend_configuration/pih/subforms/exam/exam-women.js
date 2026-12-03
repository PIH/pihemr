jq(function() {

    var hasValue = function(element) {
        return jq(element).find('.fetus-name input').val();
    };

    var hideOtherFetus = function() {
        jq('#fetus-2').hide();
        jq('#fetus-3').hide();
        jq('#fetus-4').hide();
    };

    if (!hasValue('#fetus-2') &amp;&amp; !hasValue('#fetus-3') &amp;&amp; !hasValue('#fetus-4')) {
    hideOtherFetus();
    jq('#show-more-fetus-button').show();
    }

    jq('#show-more-fetus-button').click(function() {
        jq('.fetus').show();
        jq('#show-more-fetus-button').hide();
        jq('#show-less-fetus-button').show();
    });

    jq('#show-less-fetus-button').click(function() {
        hideOtherFetus();
        jq('#show-less-fetus-button').hide();
        jq('#show-more-fetus-button').show();
    });

});
